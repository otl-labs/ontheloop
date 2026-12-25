"""The shipped form of a contract drops its change history and keeps everything else (rec-6738)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts import contracts as contract_loader
from scripts.checks.contracts import release_table
from scripts.paths import resolve
from scripts.paths.roots import ENV_VAR
from scripts.release import shipped_contract as sc
from tests.fixtures.project_root import make_fixture_project

REPO = Path(__file__).resolve().parents[2]
CONTRACTS = "docs/contracts/"
SHIPS = "release_schema_defaults"
SETTINGS = "project-configuration.yaml"
HEAD = "contract: {id: x}\n"
STRICT = ("validate_glossary", "validate_persona_contracts", "validate_ports_contract", "validate_project_configuration")


def _ships(table: release_table.Table, path: str) -> bool:
    row = table.resolve(path)
    return row is not None and (row.bucket == SHIPS or SHIPS in row.parts)


def _names() -> list[str]:
    """Contracts all or part of which ships; persona templates have no contract header and are copied as they stand."""
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    paths = [p for p in release_table.tracked_paths(REPO) if p.startswith(CONTRACTS) and p.endswith(".yaml")]
    names = [p[len(CONTRACTS) :] for p in paths if _ships(table, p)]
    return [n for n in names if not n.startswith("personas/")]


def _source(name: str) -> str:
    return (REPO / CONTRACTS / name).read_text(encoding="utf-8")


def _emptied(data: dict[str, Any]) -> dict[str, Any]:
    out = {k: [] if k in ("amendment_log", "previous_versions") else v for k, v in data.items()}
    if isinstance(data.get("fields"), dict):
        out["fields"] = {
            k: {**v, "amendment_log": []} if isinstance(v, dict) and "amendment_log" in v else v
            for k, v in data["fields"].items()
        }
    return out


@pytest.fixture(scope="module")
def shipped() -> dict[str, str]:
    return {name: sc.shipped_form(name, _source(name)) for name in _names()}


@pytest.fixture(scope="module")
def shipped_tree(shipped: dict[str, str], tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A repository of its own that holds this one's files, with every shipped contract in its shipped form."""
    root = tmp_path_factory.mktemp("shipped")
    for rel in release_table.tracked_paths(REPO):
        if (REPO / rel).is_file():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, root / rel)
    for name, text in shipped.items():
        (root / CONTRACTS / name).write_text(text, encoding="utf-8")
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        [*who, "commit", "-qm", "x"],
        ["update-ref", "refs/remotes/origin/main", "HEAD"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    return root


def test_every_shipped_contract_drops_its_history(shipped: dict[str, str]) -> None:
    assert len(shipped) >= 40
    for name, text in shipped.items():
        source = yaml.safe_load(_source(name))
        assert yaml.safe_load(text) == _emptied(source), name


def test_a_second_pass_changes_nothing(shipped: dict[str, str]) -> None:
    assert [n for n, text in shipped.items() if sc.shipped_form(n, text) != text] == []


def test_every_ritual_contract_still_loads(shipped: dict[str, str], shipped_tree: Path) -> None:
    contracts = shipped_tree / CONTRACTS
    ritual = [n for n, text in shipped.items() if yaml.safe_load(text)["contract"].get("class") in ("A", "B", "C")]
    assert ritual
    for name in ritual:
        contract_loader.resolve_refs(contract_loader.load_contract(contracts / name), contracts)


_RUN_CHECKS = """
import contextlib, json, sys
from scripts.checks import registry
from scripts.paths import current

out = {}
for name in sys.argv[1:]:
    failed = []
    with contextlib.redirect_stdout(sys.stderr), registry.outcome_scope(name):
        registry.resolve(name)(failed)
    out[name] = registry.build_outcome(name, "check", registry.pop_declaration(), bool(failed)).status, failed
print(json.dumps([str(current().project_root), out]))
"""


def _evaluators() -> list[str]:
    checks = {(yaml.safe_load(_source(n))["contract"].get("evaluator") or {}).get("check") for n in _names()}
    return sorted(c for c in checks if c)


def test_every_shipped_contract_passes_its_own_evaluator(shipped_tree: Path) -> None:
    """Run by the tree's own code, since some checks compare a module's path with the project root."""
    done = subprocess.run(
        [sys.executable, "-c", _RUN_CHECKS, *_evaluators()],
        cwd=shipped_tree,
        env={**os.environ, ENV_VAR: str(shipped_tree)},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr[-2000:]
    judged, outcomes = json.loads(done.stdout)
    assert Path(judged) == shipped_tree.resolve()
    assert {name: failed for name, (_status, failed) in outcomes.items() if failed} == {}
    assert {outcomes[name][0] for name in STRICT} == {"enforced"}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (HEAD + "amendment_log: see the pull requests\n", "amendment_log is not a list"),
        (HEAD + "fields: {a: {amendment_log: {x: 1}}}\n", "fields.a.amendment_log is not a list"),
        (HEAD + "terms: {b: {amendment_log: [x]}}\n", "change history at terms.b.amendment_log"),
        (HEAD + "terms: [{previous_versions: [x]}]\n", "change history at terms.0.previous_versions"),
        (HEAD + "settings: [{id: a}, {id: b, this_repository: x}]\n", "own block at settings.1.this_repository"),
        (HEAD + "settings: [{id: a, this_repository: null}]\n", "own block at settings.0.this_repository"),
        ("terms: {a: 1}\n", "no contract header"),
        ("[a, b]\n", "no contract header"),
        ("a: [\n", "project-configuration.yaml: "),
    ],
)
def test_what_cannot_ship_is_refused(text: str, message: str) -> None:
    with pytest.raises(sc.NotShippable, match=re.escape(message)):
        sc.shipped_form(SETTINGS, text)


def test_a_block_is_refused_only_in_the_contract_that_names_it() -> None:
    text = HEAD + "settings: [{this_repository: x}]\nterms: {amendment_log: a word}\n"
    assert yaml.safe_load(sc.shipped_form("glossary.yaml", text)) == yaml.safe_load(text)


@pytest.mark.parametrize(
    ("row", "ships"),
    [
        ("release_schema_defaults", True),
        ("repository_only", False),
        ("{split: [release_schema_defaults, repository_only], rec: rec-1}", False),
        ("{candidate: release_schema_defaults, rec: rec-1}", False),
    ],
)
def test_the_build_ships_only_a_contract_classified_as_shipping(row: str, ships: bool, tmp_path: Path) -> None:
    project = resolve(make_fixture_project(tmp_path))
    contracts = project.project_root / CONTRACTS
    contracts.mkdir(parents=True, exist_ok=True)
    (contracts / "a.yaml").write_text(HEAD + "amendment_log: [x]\nb: 1\n", encoding="utf-8")
    table = f"directories: {{}}\nfiles:\n  docs/contracts/a.yaml: {row}\n"
    (contracts / "release-classification.yaml").write_text(table, encoding="utf-8")
    if ships:
        assert yaml.safe_load(sc.shipped_contract("a.yaml", project)) == {"contract": {"id": "x"}, "amendment_log": [], "b": 1}
    else:
        with pytest.raises(sc.NotShippable, match="only a release_schema_defaults contract ships"):
            sc.shipped_contract("a.yaml", project)


def test_an_unclassified_contract_is_refused(tmp_path: Path) -> None:
    project = resolve(make_fixture_project(tmp_path))
    contracts = project.project_root / CONTRACTS
    contracts.mkdir(parents=True, exist_ok=True)
    (contracts / "release-classification.yaml").write_text("directories: {}\nfiles: {}\n", encoding="utf-8")
    with pytest.raises(sc.NotShippable, match="unclassified"):
        sc.shipped_contract("a.yaml", project)
