"""The persona index's two parts, joined as one document (rec-7809)."""

from __future__ import annotations

import copy
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from ontheloop.paths.roles import PROJECT_ROLES, PathRoleError, shipped_roles
from scripts.persona_contracts.schema import load_index
from scripts.personas import execute, persona_index, resolve_pr, route

ROOT = Path(__file__).resolve().parents[2]
SHIPPED, OWN = persona_index.rels()


def _parts() -> tuple[dict[str, Any], dict[str, Any]]:
    return persona_index.load_parts(ROOT)


def _tree(tmp_path: Path, *rels: str) -> Path:
    for rel in rels:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    return tmp_path


def _implementation(index: dict[str, Any], persona: str) -> dict[str, Any]:
    return next(row["implementation"] for row in index["personas"] if row["persona"] == persona)


def test_the_join_restores_every_moved_value() -> None:
    shipped, own = _parts()
    index = persona_index.join(shipped, own)
    assert index["personas"][-len(own["personas"]) :] == own["personas"]
    names = [row["persona"] for row in index["personas"]]
    assert names == [row["persona"] for row in (*shipped["personas"], *own["personas"])]
    assert len(names) == len(set(names))
    assert index["fixture_kind"]["personas"] == ["canary_persona"]
    assert index["apply_verdict_personas"] == ["terraform_plan_reviewer"]
    assert _implementation(index, "implement_agent") == {"status": "pending", "owning_item": "T4.15:c14"}
    assert _implementation(index, "plan_agent") == {"status": "pending", "owning_item": "T4.31:c2"}
    owners = {c["id"]: c["binding"]["litellm"]["owning_item"] for c in index["capability_vocabulary"]["capabilities"]}
    assert owners == own["owning_items"]["capabilities"]


def test_the_join_leaves_both_parts_as_they_were() -> None:
    shipped, own = _parts()
    before = copy.deepcopy((shipped, own))
    persona_index.join(shipped, own)["personas"][-1]["kind"] = "changed"
    assert (shipped, own) == before


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda s, o: o.pop("owning_items"), "must hold exactly"),
        (lambda s, o: o.update(extra=1), "must hold exactly"),
        (lambda s, o: o.update(personas={}), "personas is not a list"),
        (lambda s, o: o["personas"].append("x"), "personas is not a list of mappings"),
        (lambda s, o: o["owning_items"].pop("capabilities"), "owning_items must hold exactly"),
        (lambda s, o: o["personas"].append({"persona": "plan_critic", "kind": "fixture"}), "repeats the shipped personas"),
        (
            lambda s, o: o["owning_items"]["personas"].update(plan_critic="T4.29:c3"),
            "does not leave open",
        ),
        (lambda s, o: o["owning_items"]["capabilities"].update(fly="T4.29:c3"), "does not leave open"),
        (lambda s, o: s["fixture_kind"].update(personas=[]), f"belong in {OWN}"),
        (lambda s, o: s.update(apply_verdict_personas=[]), f"belong in {OWN}"),
        (lambda s, o: s["personas"][0]["implementation"].update(owning_item="x"), "names an owning_item for persona"),
        (
            lambda s, o: s["capability_vocabulary"]["capabilities"][0]["binding"]["litellm"].update(owning_item="x"),
            "names an owning_item for capability",
        ),
        (lambda s, o: s.pop("personas"), "personas is not a list of mappings"),
        (lambda s, o: s.pop("fixture_kind"), f"belong in {OWN}"),
        (lambda s, o: s["capability_vocabulary"]["capabilities"][0].update(binding=["x"]), "not a mapping of mappings"),
        (lambda s, o: s["capability_vocabulary"]["capabilities"][0].update(binding=None), "not a mapping of mappings"),
        (lambda s, o: s["capability_vocabulary"]["capabilities"][0].update(binding={"litellm": "x"}), "not a mapping of"),
    ],
)
def test_a_misfit_is_refused(change: Callable[[dict[str, Any], dict[str, Any]], Any], message: str) -> None:
    shipped, own = _parts()
    change(shipped, own)
    with pytest.raises(ValueError, match=message):
        persona_index.join(shipped, own)


def test_a_role_table_without_the_role_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(persona_index, "rel_in_table", lambda *_: None)
    with pytest.raises(PathRoleError, match=persona_index.INSTANCE_ROLE):
        persona_index.rels()


def test_a_name_comes_from_the_shipped_table_and_never_from_a_project(fixture_project: Path) -> None:
    table = fixture_project / "ontheloop" / PROJECT_ROLES
    table.parent.mkdir()
    table.write_text("roles:\n  test_fixtures: {root: project, path: x/, required: true}\n", encoding="utf-8")
    assert persona_index.rel("test_fixtures") == shipped_roles().roles["test_fixtures"].path
    for name in ("logs", "ci_rca_taxonomy"):
        with pytest.raises(PathRoleError, match=name):
            persona_index.rel(name)


def test_the_instance_role_is_named_the_same_in_every_home() -> None:
    index = yaml.safe_load((ROOT / "docs/contracts/executor-personas.yaml").read_text(encoding="utf-8"))
    population = yaml.safe_load((ROOT / "docs/contracts/contract-population.yaml").read_text(encoding="utf-8"))
    (subtree,) = (row for row in population["declared_subtrees"] if row["index"] == "executor-personas.yaml")
    named = {
        "scripts/personas/persona_index.py": persona_index.INSTANCE_ROLE,
        "executor-personas.yaml instance_part.role": index["instance_part"]["role"],
        "contract-population.yaml declared_subtrees.instance_role": subtree["instance_role"],
    }
    assert set(named.values()) <= set(shipped_roles().roles), named
    assert len(set(named.values())) == 1, named


def test_a_project_with_no_part_of_its_own_has_the_shipped_personas(tmp_path: Path) -> None:
    root = _tree(tmp_path, SHIPPED)
    shipped, _ = _parts()
    index = load_index(root)
    assert [row.persona for row in index.personas] == [row["persona"] for row in shipped["personas"]]
    assert index.fixture_kind.personas == [] == index.apply_verdict_personas
    assert execute.fixture_personas(root) == []
    assert route.bound_personas(root) == route.bound_personas(ROOT)


@pytest.mark.parametrize("text", ["personas: [unclosed\n", "", "personas: []\n"])
def test_a_broken_own_part_keys_no_persona_and_stops_the_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    root = _tree(tmp_path / "main", SHIPPED, OWN)
    (root / OWN).write_text(text, encoding="utf-8")
    assert execute.keyed_personas(root) == [] == execute.fixture_personas(root)
    with pytest.raises(ValueError, match=OWN):
        route.bound_personas(root)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    with pytest.raises(ValueError, match=OWN):
        resolve_pr.trusted_plan_reviewer()


def test_the_module_loads_without_pydantic_or_a_project(tmp_path: Path) -> None:
    code = (
        f"import sys; sys.modules['pydantic'] = None; sys.path.insert(0, {str(ROOT)!r})\n"
        "from pathlib import Path\n"
        "from scripts.personas import persona_index\n"
        f"print(*(row['persona'] for row in persona_index.load(Path({str(ROOT)!r}))['personas']))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], cwd=tmp_path, env={}, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert {"plan_critic", "canary_persona"} <= set(done.stdout.split())
