"""The shipped form of a contract drops its change history and this repository's own values, and nothing else (rec-6738)."""

from __future__ import annotations

import functools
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
from scripts.checks import registry
from scripts.checks.contracts import release_table
from scripts.contract_rules import parse_yaml
from scripts.decisions.ids import load_id_grammar, parse_decision_id
from scripts.paths import ProjectPaths, resolve, role
from scripts.paths.roots import ENV_VAR
from scripts.release import shipped_contract as sc
from tests.fixtures.declared_testpaths import declare_source_roots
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


def _expected(name: str, data: dict[str, Any]) -> dict[str, Any]:
    """The parsed source with its history lists empty and the values that say how this repository settled it gone."""
    own = ("ratified_at", "ratified_via", "landed_by", "last_updated", "decisions_cited")
    out = {k: v for k, v in _emptied(data).items() if k not in own}
    header = {k: v for k, v in data["contract"].items() if k != "ratified_at"}
    if "ratified_via" in header:
        header["ratified_via"] = "Decision 240" if name == "glossary.yaml" else "the upstream repository"
    if "projects_to" in header:
        for key in ("generator", "note"):
            header["projects_to"].pop(key, None)
    header.pop("provisional_v0", None)
    if "principal_classes" in (header.get("governance") or {}):
        header["governance"] = {k: v for k, v in header["governance"].items() if k != "principal_classes"}
    return {**out, "contract": header}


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
        ["-c", "core.looseCompression=0", "add", "-A"],
        [*who, "commit", "-qm", "x"],
        ["update-ref", "refs/remotes/origin/main", "HEAD"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    return root


_CITATION = re.compile(r"\b(?:Decisions?[\s-]+|dec[-:]|otl-)\d|\d cl\.")
_CITING = frozenset({"decision", "decisions", "dec", "otl", "clause", "cl", "c", "to"})


def _uncited(node: Any) -> Any:
    """The node with each string that cites a decision as its words and numbers, without the words that spell a citation."""
    if isinstance(node, dict):
        return {_uncited(key): _uncited(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_uncited(value) for value in node]
    if not isinstance(node, str) or not _CITATION.search(node):
        return node
    words = re.findall(r"\d+|[^\W\d]+", node)
    return tuple(int(word) if word.isdecimal() else word for word in words if word.lower() not in _CITING)


def test_every_shipped_contract_drops_its_history(shipped: dict[str, str]) -> None:
    assert len(shipped) >= 40
    for name, text in shipped.items():
        source = yaml.safe_load(_source(name))
        assert _uncited(yaml.safe_load(text)) == _uncited(_expected(name, source)), name


_OURS = re.compile(r"\bDecisions?[\s-]+#?\d+|\bdec[-:]\d+")


def test_decisions_are_cited_by_otl_id(shipped: dict[str, str]) -> None:
    ids = {name: re.findall(r"\botl-\d+(?:#c\d+)?", text) for name, text in shipped.items()}
    assert sum(len(found) for found in ids.values()) >= 500
    # Loaded once for every id: without it, parse_decision_id reads the contract on each call (rec-7209).
    grammar = load_id_grammar()
    for found in ids.values():
        assert [i for i in found if parse_decision_id(i, grammar=grammar).issuer != "otl"] == []
    for name, text in shipped.items():
        data = yaml.safe_load(text)
        kept = dict(_samples(name, data))
        left = {path: value for path, value in sc._strings(data) if _OURS.search(value.replace(kept.get(path) or "\0", ""))}
        assert left.keys() <= {path for path, sample in kept.items() if sample is None}, name


def _samples(name: str, data: dict[str, Any]) -> list[tuple[str, str | None]]:
    specs = sc.SAMPLES.get(name, {}).items()
    return [(path, sample) for spec, sample in specs for _h, _k, path in sc._sites(data, tuple(spec.split(".")))]


def test_every_sample_is_still_in_its_contract() -> None:
    for name, specs in sc.SAMPLES.items():
        data = yaml.safe_load(_source(name))
        for spec, sample in specs.items():
            held = [holder[key] for holder, key, _path in sc._sites(data, tuple(spec.split(".")))]
            assert any((sample or value) in value and _OURS.search(sample or value) for value in held), (name, spec)


def test_a_sample_ships_as_written_and_the_text_around_it_does_not() -> None:
    text = (
        "contract: {id: x}\nfields: {id: {description: 'an id (e.g. dec-084), Decision 84 cl.2'}, b: {description: dec-084}}\n"
    )
    form = yaml.safe_load(sc.shipped_form("ops_decisions.yaml", text))
    assert form["fields"]["id"]["description"] == "an id (e.g. dec-084), otl-084#c2"
    assert form["fields"]["b"]["description"] == "otl-084"


def test_a_key_is_cited_by_otl_id_too() -> None:
    assert yaml.safe_load(sc.shipped_form("a.yaml", HEAD + "rules: {Decision 84: [dec-084, 84]}\n"))["rules"] == {
        "otl-084": ["otl-084", 84]
    }


def test_a_citation_with_no_otl_form_is_refused() -> None:
    with pytest.raises(
        sc.NotShippable, match=re.escape("a.yaml: rules.0 cites a decision in a form with no otl id (otl-122, 116)")
    ):
        sc.shipped_form("a.yaml", HEAD + "rules: ['see Decision 122, 116']\n")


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


@functools.cache
def _evaluators() -> list[str]:
    # parse_yaml is the same safe load through libyaml, about six times as fast.
    checks = {(parse_yaml(_source(n))["contract"].get("evaluator") or {}).get("check") for n in _names()}
    return sorted(c for c in checks if c)


# Six keeps the two slowest evaluators in different shares; read the setup times again when that changes.
SHARES = 6
# These judge what a diff adds or changes, and the shipped tree has no diff.
NOT_ENFORCED = frozenset({"validate_data_model_standard", "validate_plan_item_outcomes", "validate_vp_replay"})


@functools.cache
def _run_share(share: int, tree: Path) -> dict[str, list[Any]]:
    evaluators = _evaluators()
    assert {*STRICT, *NOT_ENFORCED} <= set(evaluators)
    assert len(evaluators) >= SHARES
    names = evaluators[share::SHARES]
    done = subprocess.run(
        [sys.executable, "-c", _RUN_CHECKS, *names],
        cwd=tree,
        env={**os.environ, ENV_VAR: str(tree)},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr[-2000:]
    judged, found = json.loads(done.stdout)
    assert Path(judged) == tree.resolve()
    assert found.keys() == set(names)
    return found


@pytest.fixture(params=range(SHARES))
def outcomes(request: pytest.FixtureRequest, shipped_tree: Path) -> dict[str, list[Any]]:
    """The status and failures of one share of the evaluators, run by the tree's own code, since some checks compare a
    module's path with the project root; in shares, so that no test comes near the per-test time limit. Not module-scoped:
    the run would then start before tests/conftest.py strips the AWS and push variables from the environment."""
    return _run_share(request.param, shipped_tree)


def test_every_shipped_contract_passes_its_own_evaluator(outcomes: dict[str, list[Any]]) -> None:
    assert {name: failed for name, (_status, failed) in outcomes.items() if failed} == {}


def test_only_the_expected_evaluators_skip(outcomes: dict[str, list[Any]]) -> None:
    assert NOT_ENFORCED.isdisjoint(STRICT)
    assert {name for name, (status, _failed) in outcomes.items() if status != "enforced"} == NOT_ENFORCED & outcomes.keys()


@pytest.mark.parametrize(
    "changed",
    [
        *({"validate_other": status} for status in sorted(registry.STATUS_VOCABULARY - {"enforced"})),
        *({name: "enforced"} for name in sorted(NOT_ENFORCED)),
        {"validate_other": "skipped", min(NOT_ENFORCED): "enforced"},
    ],
)
def test_the_skip_comparison_refuses_planted_changes(changed: dict[str, str]) -> None:
    statuses = {"validate_other": "enforced", **dict.fromkeys(NOT_ENFORCED, "skipped")}
    test_only_the_expected_evaluators_skip({name: [status, []] for name, status in statuses.items()})
    test_only_the_expected_evaluators_skip({"validate_other": ["enforced", []]})
    with pytest.raises(AssertionError):
        test_only_the_expected_evaluators_skip({name: [status, []] for name, status in {**statuses, **changed}.items()})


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
    ("value", "found"),
    [
        ("owned by rec-4763", "a recommendation (rec-4763)"),
        ("see PLAN-some-slug", "a plan (PLAN-some-slug)"),
        ("lands with T4.40", "a roadmap item (T4.40)"),
        ("retired at T-1.9", "a roadmap item (T-1.9)"),
        ("per CD.25", "a candidate decision (CD.25)"),
        ("code in This repository", "this repository (This repository)"),
        ("only the telemetry verbs (slice 2a-2)", "a work label (slice 2a-2)"),
        ("built by Plan 3 part 1", "a work label (Plan 3)"),
        ("a slice of rows, the plan, slice-2 and floorplan 3", None),
        ("retried by scripts/validate.py", "code that does not ship (scripts/validate.py)"),
        ("tests/release/test_x.py::test_y holds it", "code that does not ship (tests/release/test_x.py)"),
        ("scripts.rec_relevance.probe decides", "code that does not ship (scripts.rec_relevance.probe)"),
        ("tests.release", "code that does not ship (tests.release)"),
        (
            "enforced by validate_hermetic_fast_tier_collectability, daily",
            "a check that does not ship (validate_hermetic_fast_tier_collectability)",
        ),
        (
            "its calendar leg (validate_arrival_residual_review)",
            "a check that does not ship (validate_arrival_residual_review)",
        ),
        ("held by validate_check_accounting, coverage_baseline and validate_no_such_check", None),
        ("rec-NNNN, PLAN-{slug}, Decision 199 and at 11:39", None),
        ("scripts/paths/contracts.py, scripts.paths.contracts.contract and docs/plans/", None),
        ("scripts.recs_related, scripts/recs_related and scripts.recs_related.anything", None),
    ],
)
def test_a_name_only_this_repository_has_is_found(value: str, found: str | None) -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    text = yaml.safe_dump({"a": [{"b": value}], value: 1})
    expected = [f"a.0.b names {found}", f"{value} names {found}"] if found else []
    assert sc.own_names(text, table) == expected


def test_a_date_is_found_in_a_rule_and_nowhere_else() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    text = yaml.safe_dump({"audit_invariants": ["holds from 2026-10-15 on", "at 11:39"], "fields": {"a": "since 2026-10-15"}})
    assert sc.own_names(text, table) == ["audit_invariants.0 names a date (2026-10-15)"]


def test_a_timestamp_in_a_rule_is_found() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    text = "audit_invariants: ['since 2026-10-09T11:00:00Z', {2026-10-10 11:00:00: x, a: {b: 2026-10-11, c: 2026-10-123}}]\n"
    found = [name.rpartition(" ")[2] for name in sc.own_names(text, table)]
    assert found == ["(2026-10-09)", "(2026-10-10)", "(2026-10-11)"]


def test_a_name_split_over_two_lines_is_found() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    text = yaml.safe_dump({"a": "code in this\nrepository"})
    assert sc.own_names(text, table) == ["a names this repository (this repository)"]


@pytest.mark.parametrize("identity", ["frozen_identifiers: [", "frozen_identifiers: {families: [{kind: x}]}\n", "[]\n", None])
def test_an_unreadable_identity_list_is_a_reason_not_a_crash(tmp_path: Path, identity: str | None) -> None:
    project, table = _project(tmp_path, {"a.yaml": SHIPS}, {"a.yaml": HEAD})
    listed = project.project_root / CONTRACTS / "public-identity.yaml"
    listed.unlink() if identity is None else listed.write_text(identity, encoding="utf-8")
    (reason,) = sc.unshippable(table, [CONTRACTS + "a.yaml"], project)
    assert "public-identity.yaml" in reason


def test_undeclared_source_roots_are_a_reason_not_a_crash(tmp_path: Path) -> None:
    project, table = _project(tmp_path, {"a.yaml": SHIPS}, {"a.yaml": HEAD})
    (reason,) = sc.unshippable(table, [CONTRACTS + "a.yaml"], project)
    assert reason.startswith("code names cannot be judged: ") and "is not declared" in reason


def test_a_contract_that_is_not_utf8_is_a_reason_not_a_crash(tmp_path: Path) -> None:
    project, table = _project(tmp_path, {"a.yaml": SHIPS}, {"a.yaml": HEAD})
    (project.project_root / CONTRACTS / "a.yaml").write_bytes(b"note: \xff\n")
    (reason,) = sc.unshippable(table, [CONTRACTS + "a.yaml"], project)
    assert reason.startswith("a.yaml: ")


def test_every_family_of_deployed_names_is_found() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    families = yaml.safe_load(_source("public-identity.yaml"))["frozen_identifiers"]["families"]
    names = [n for row in families for n in row["family"].split(", ")]
    assert len(names) >= 15
    for name in names:
        used = name.replace("*", "some-thing") if name.endswith("*") else f"{name}some-thing" if name.endswith("/") else name
        assert sc.own_names(yaml.safe_dump({"a": f"run by {used}."}), table) == [f"a names a deployed resource ({used})"]
    assert sc.own_names("a: the PlatformDevice, my-agent-platform-x and agent_platforms", table) == []


def test_a_deployed_name_inside_an_arn_or_a_longer_name_is_found() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    families = yaml.safe_load(_source("public-identity.yaml"))["frozen_identifiers"]["families"]
    names = [n.rstrip("*") for row in families for n in row["family"].split(", ")]
    paths = [f"{n}some-thing" for n in names if n.startswith("/")]
    exact = [n for n in names if not n.endswith(("-", "/"))]
    assert len(paths) >= 2 and "agent_platform" in exact
    uses = [(f"{before}{p}", p) for p in paths for before in ("arn:aws:ssm:region:account:parameter", "the parameter")]
    uses += [(longer, longer) for n in exact for longer in (f"{n}_admin", f"{n}-write", f"{n}Role", f"{n}2")]
    uses += [(f"${{NAME:-{n}}}", n) for n in (*exact, "agent-platform-lake")]
    for used, name in uses:
        assert sc.own_names(yaml.safe_dump({"a": f"run by {used}."}), table) == [f"a names a deployed resource ({name})"], used
    for other in [f"{n}s" for n in exact] + [f"my-{n}" for n in exact] + [f"my{n}" for n in exact]:
        assert sc.own_names(yaml.safe_dump({"a": f"run by {other}."}), table) == [], other


@pytest.mark.parametrize(
    ("name", "ships"),
    [
        ("scripts.pkg", True),
        ("scripts.pkg.new.attribute", True),
        ("scripts.pkg.ours", False),
        ("scripts.pkg.ours.attribute", False),
        ("scripts/pkg/ours.py", False),
        ("scripts.one", True),
        ("scripts.one.attribute", True),
        ("scripts.two", False),
    ],
)
def test_the_nearest_row_says_whether_code_ships(name: str, ships: bool) -> None:
    text = "directories: {scripts/: repository_only, scripts/pkg/: core_engine}\n"
    text += "files: {scripts/pkg/ours.py: repository_only, scripts/one.py: core_engine}\n"
    found = sc.own_names(f"a: {name}\n", release_table.loads(text))
    assert found == ([] if ships else [f"a names code that does not ship ({name})"])


def test_a_prefixed_code_path_is_found() -> None:
    table = release_table.loads("directories: {bin/: repository_only, scripts/: core_engine}\nfiles: {}\n")
    for root in ("./", "$ROOT/", '"${ROOT:-.}/', "$(git rev-parse --show-toplevel)/"):
        text = yaml.safe_dump({"a": f"run {root}bin/run, then {root}scripts/x.py"})
        assert sc.own_names(text, table) == ["a names code that does not ship (bin/run)"], root


def test_code_is_looked_for_in_every_declared_source_root(tmp_path: Path) -> None:
    project, _ = _project(tmp_path, {"a.yaml": SHIPS}, {})
    declare_source_roots(project.project_root, "lib", "packages/kit/src/kit")
    table = release_table.loads("directories: {lib/: repository_only, packages/: repository_only}\nfiles: {}\n")
    text = "a: lib/x.py, lib.x, packages/kit/src/kit/y.py, kit.y and scripts/z.py\n"
    said = "a names code that does not ship ({})"
    assert sc.own_names(text, table, project) == [said.format(n) for n in ("lib/x.py", "lib.x", "packages/kit/src/kit/y.py")]


def _project(tmp_path: Path, rows: dict[str, str], texts: dict[str, str]) -> tuple[ProjectPaths, release_table.Table]:
    project = resolve(make_fixture_project(tmp_path))
    contracts = project.project_root / CONTRACTS
    contracts.mkdir(parents=True, exist_ok=True)
    for name, text in {"public-identity.yaml": _source("public-identity.yaml"), **texts}.items():
        (contracts / name).write_text(text, encoding="utf-8")
    files = "".join(f"  {CONTRACTS}{name}: {row}\n" for name, row in rows.items())
    (contracts / "release-classification.yaml").write_text(f"directories: {{}}\nfiles:\n{files}", encoding="utf-8")
    return project, release_table.load(contracts / "release-classification.yaml")


def test_a_contract_that_names_ours_is_refused_until_it_moves_to_a_comment(tmp_path: Path) -> None:
    rows = {"a.yaml": SHIPS, "b.yaml": SHIPS, "gone.yaml": SHIPS, "personas/p.yaml": SHIPS}
    rows["split.yaml"] = "{split: [release_schema_defaults, repository_only], rec: rec-1}"
    named, noted = HEAD + "note: owned by rec-12\n", HEAD + "# owned by rec-12\nnote: open\n"
    project, table = _project(tmp_path, rows, {"a.yaml": named, "b.yaml": noted, "split.yaml": named})
    declare_source_roots(project.project_root)
    with pytest.raises(sc.NotShippable, match=re.escape("a.yaml: note names a recommendation (rec-12)")):
        sc.shipped_contract("a.yaml", project)
    assert "rec-12" not in sc.shipped_contract("b.yaml", project)
    listed = [CONTRACTS + name for name in rows] + ["docs/plans/a.yaml"]
    first, second = sc.unshippable(table, listed, project)
    assert first == "a.yaml: note names a recommendation (rec-12)" and "gone.yaml" in second


@pytest.mark.parametrize(
    "name",
    [
        "ops_decisions",
        "ops_entity_counters",
        "ops_projects",
        "ops_recommendations",
        "ops_tenants",
        "telemetry-model-usage",
        "telemetry_agents",
        "telemetry_observations",
        "telemetry_persona_findings",
        "telemetry_sessions",
        "telemetry_transcripts",
        "verification-registry",
    ],
)
def test_a_table_contract_ships(name: str) -> None:
    shipped = yaml.safe_load(sc.shipped_contract(f"{name}.yaml"))
    assert shipped["fields"].keys() == yaml.safe_load(_source(f"{name}.yaml"))["fields"].keys()
    assert not {"generator", "note"} & set(shipped["contract"].get("projects_to") or {})


def test_the_first_contracts_ship() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    for name in ("observation-id.yaml", "session-id.yaml"):
        assert yaml.safe_load(sc.shipped_contract(name))["fields"], name
    assert sc.unshippable(table, release_table.tracked_paths(REPO)) == []


def test_the_data_modelling_standard_ships_without_our_arrival_rows() -> None:
    form = yaml.safe_load(sc.shipped_contract("data-modeling-standard.yaml"))
    assert set(form["arrival_expectations"]) == {"home", "kinds", "fields", "mechanical"}
    text = _source("data-modeling-standard.yaml").replace("  kinds:\n", "  tables: {t: {kind: waived}}\n  kinds:\n", 1)
    with pytest.raises(sc.NotShippable, match="own block at arrival_expectations.tables"):
        sc.shipped_form("data-modeling-standard.yaml", text)


@pytest.mark.parametrize("name", ["reader", "telemetry_content_reader", "telemetry_reader", "telemetry_writer", "writer"])
def test_a_verb_contract_ships(name: str) -> None:
    name = f"ducklake_{name}"
    shipped = yaml.safe_load(sc.shipped_contract(f"{name}.yaml"))
    source = yaml.safe_load(_source(f"{name}.yaml"))
    assert _uncited(shipped["verbs"]) == _uncited(source["verbs"])
    assert _uncited(shipped["audit_invariants"]) == _uncited(source["audit_invariants"])
    assert "provisional_v0" not in shipped["contract"] and "principal_classes" not in shipped["contract"]["governance"]


@pytest.mark.parametrize("name", ["parent-observation-id", "project-id", "telemetry-event-envelope", "tenant-id"])
def test_an_identity_contract_ships(name: str) -> None:
    """The whole contract ships: nothing leaves it but its history and the values that say how it was settled here."""
    file = f"{name}.yaml"
    assert _uncited(yaml.safe_load(sc.shipped_contract(file))) == _uncited(_expected(file, yaml.safe_load(_source(file))))


RULE_CONTRACTS = (
    "_joins", "check-manifest", "item-outcomes", "read-engine", "recommendation-relevance", "telemetry-lexicon",
    "telemetry-metadata-keys", "vp-red-before",
)  # fmt: skip


@pytest.mark.parametrize("name", RULE_CONTRACTS)
def test_a_rule_contract_with_no_rows_of_our_own_ships(name: str) -> None:
    form = yaml.safe_load(sc.shipped_contract(f"{name}.yaml"))
    assert form["amendment_log"] == [] and set(form) - {"contract", "amendment_log"}


@pytest.mark.parametrize("name", ["decision-entry", "decision-kind"])
def test_the_decision_contracts_ship(name: str) -> None:
    assert yaml.safe_load(sc.shipped_contract(f"{name}.yaml"))["contract"]["id"] == name


def test_the_residue_block_cannot_come_back_to_decision_entry() -> None:
    text = _source("decision-entry.yaml").replace(
        "field_grammar:\n", "field_grammar:\n  projection_residue: {rows: [60]}\n", 1
    )
    with pytest.raises(sc.NotShippable, match="own block at field_grammar.projection_residue"):
        sc.shipped_form("decision-entry.yaml", text)


def test_contract_population_ships_without_our_rows() -> None:
    name = "contract-population.yaml"
    shipped, own = (
        yaml.safe_load(sc.shipped_contract(name)),
        yaml.safe_load(role("contract_population_rows").read_text("utf-8")),
    )
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    listed = {row: _ships(table, CONTRACTS + row) for row in {**shipped["evaluator_coverage"], **own["evaluator_coverage"]}}
    assert {row for row, ships in listed.items() if ships} == set(shipped["evaluator_coverage"])
    for block, key in (
        ("ratchet", "grandfathered_max"),
        ("ratchet", "status_active_max"),
        ("amendment_log_retention", "exempt_files"),
    ):
        back = yaml.safe_load(_source(name))
        back[block][key] = own[block][key]
        with pytest.raises(sc.NotShippable, match=f"own block at {block}.{key}"):
            sc.shipped_form(name, yaml.safe_dump(back))


def test_the_glossary_ships_and_may_only_mention_this_repository() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    form = sc.shipped_contract("glossary.yaml")
    mentions = sorted(path for _name, path, _what in sc.MENTIONED)
    assert sorted(n.split()[0] for n in sc.own_names(form, table)) == mentions
    used = form.replace("the upstream repository", "this repository", 1)
    assert sc.own_names(form, table, name="glossary.yaml") == [] and used != form
    assert sc.own_names(used, table, name="glossary.yaml")
    assert sc.own_names(form.replace("written: this repository", "written: rec-12"), table, name="glossary.yaml")
    assert sc.own_names(form, table, name="session-id.yaml")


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
    declare_source_roots(project.project_root)
    contracts = project.project_root / CONTRACTS
    contracts.mkdir(parents=True, exist_ok=True)
    (contracts / "a.yaml").write_text(HEAD + "amendment_log: [x]\nb: 1\n", encoding="utf-8")
    (contracts / "public-identity.yaml").write_text(_source("public-identity.yaml"), encoding="utf-8")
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


def test_check_accounting_ships_without_our_residuals() -> None:
    assert yaml.safe_load(sc.shipped_contract("check-accounting.yaml"))["discrimination_rule"]
    text = _source("check-accounting.yaml") + "decision_181_residuals: {merge_gate: {status: unenforced_residual}}\n"
    with pytest.raises(sc.NotShippable, match="own block at decision_181_residuals"):
        sc.shipped_form("check-accounting.yaml", text)
