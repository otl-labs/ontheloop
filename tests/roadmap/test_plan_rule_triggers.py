"""A registration rule's trigger, and the two live rules that name the release classification table (rec-5819)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks import _common
from scripts.checks.contracts import release_table
from scripts.roadmap import plan_obligations, plan_rule_triggers
from tests.fixtures import plan_lint_fixtures as fx

TABLE = release_table.ROWS_REL
LOG = release_table.CONTRACT_REL
LISTING = {"files": {"kept/one.txt": "a", "README": "a"}, "directories": {"src/": "a", "kept/": "a"}, "exact_only": ["kept/"]}
LISTING["ledger"] = {"homes": {"x": 1}, "paths": {"a": ["config/a.yaml"], "b": ["config/sub/"], "c": []}}
SPEC = {"listing": "list.yaml", "entries": ["files", "directories"], "exact_only": "exact_only"}


def _findings(tmp_path: Path, *rows: tuple[str, str]) -> str:
    plan = fx.make_plan(*((file, action, "amendment_log") for file, action in rows))
    path = fx.write_yaml(tmp_path, "PLAN-fixture.yaml", plan)
    return "\n".join(f for f in plan_obligations.evaluate_plan(path) if TABLE in f or LOG in f)


@pytest.mark.parametrize(
    "new",
    [
        "docs/contracts/new-thing.yaml",
        "docs/contracts/personas/new_persona.yaml",
        ".claude/skills/new-skill/SKILL.md",
        ".claude/commands/new.md",
        "NEW-ROOT-FILE.md",
        "new_top/thing.py",
        "config/new_settings.yaml",
        "config/agent/new.yaml",
    ],
)
def test_new_contract_scope_row_obligates_release_classification_row(tmp_path: Path, new: str) -> None:
    assert new in _findings(tmp_path, (new, "Create"))
    needs_row = not new.startswith("config/")  # a config/ file has a folder row, so it needs its destinations entry alone
    assert (TABLE in _findings(tmp_path, (new, "Create"), (LOG, "Modify"))) is needs_row
    assert LOG in _findings(tmp_path, (new, "Create"), (TABLE, "Modify"))
    assert _findings(tmp_path, (new, "Create"), (TABLE, "Modify"), (LOG, "Modify")) == ""


@pytest.mark.parametrize(
    ("file", "action"),
    [
        ("scripts/roadmap/new_module.py", "Create"),
        ("docs/plans/PLAN-new.yaml", "Create"),
        ("config/terraform/new.tf", "Create"),
        ("docs/contracts/new-thing.yaml", "Modify"),
        ("docs/contracts/vp-red-before.yaml", "Create"),
    ],
)
def test_a_path_the_table_covers_needs_no_row(tmp_path: Path, file: str, action: str) -> None:
    assert _findings(tmp_path, (file, action)) == ""


def test_the_live_rule_and_the_table_agree_on_every_path() -> None:
    assert plan_obligations.validate_obligation_grammar() == []
    rules, _ = plan_obligations.load_obligation_map()
    (rule,) = [r for r in rules if r["trigger"].get("uncovered_by", {}).get("entries") == ["files", "directories"]]
    table = release_table.load()
    exact = [f"{folder}zz/new.yaml" for folder in table.exact_only]
    paths = [*release_table.tracked_paths(), *exact, *(f"{d}zz.py" for d in table.directories), "ZZ.md", "zz/a.py"]
    hit, problems = plan_rule_triggers.hits(rule, [{"file": p, "action": "Create"} for p in paths], _common.ROOT)
    assert problems == []
    assert {row["file"] for row, _ in hit} == {p for p in paths if table.resolve(p) is None} >= {*exact, "ZZ.md", "zz/a.py"}


def _hits(tmp_path: Path, trigger: Any, *files: str, listing: str | None = None) -> tuple[list[str], str | None]:
    (tmp_path / "list.yaml").write_text(yaml.safe_dump(LISTING) if listing is None else listing, encoding="utf-8")
    scope = [{"file": f, "action": "Create"} for f in files]
    found, problems = plan_rule_triggers.hits({"trigger": trigger}, scope, tmp_path)
    assert len(problems) <= 1
    return [row["file"] for row, _ in found], next(iter(problems), None)


def test_a_row_counts_only_when_no_entry_covers_it(tmp_path: Path) -> None:
    trigger = {"file_pattern": ".", "action": "Create", "uncovered_by": SPEC}
    files = ("src/a.py", "README", "kept/one.txt", "kept/two.txt", "other/a", "README2")
    assert _hits(tmp_path, trigger, *files) == (["kept/two.txt", "other/a", "README2"], None)
    ledger = {"listing": "list.yaml", "entries": ["ledger.paths.*"]}
    files = ("config/a.yaml", "config/sub/b.yaml", "config/c.yaml")
    assert _hits(tmp_path, {"file_pattern": "^config/", "uncovered_by": ledger}, *files) == (["config/c.yaml"], None)


@pytest.mark.parametrize("place", ["filez", "files.nothing", "ledger.homes.x", "*.nothing"])
def test_a_place_that_is_not_there_is_reported_never_read_as_empty(tmp_path: Path, place: str) -> None:
    for spec in ({**SPEC, "entries": ["files", place]}, {**SPEC, "exact_only": place}):
        found, problem = _hits(tmp_path, {"file_pattern": ".", "uncovered_by": spec}, "a")
        assert found == [] and problem is not None and f"no mapping or list at {place}" in problem


@pytest.mark.parametrize("text", ["a: [", "just text", ""])
def test_an_unreadable_listing_is_reported_and_never_raises(tmp_path: Path, text: str) -> None:
    found, problem = _hits(tmp_path, {"file_pattern": ".", "uncovered_by": SPEC}, "a", listing=text)
    assert found == [] and problem is not None and problem.startswith("list.yaml cannot be read as a listing")
    found, problem = _hits(tmp_path, {"file_pattern": ".", "uncovered_by": {**SPEC, "listing": "none.yaml"}}, "a")
    assert found == [] and problem is not None and "none.yaml" in problem


def test_a_rule_whose_listing_cannot_be_read_is_a_finding_of_the_plan() -> None:
    rule = {
        "trigger": {"file_pattern": ".", "uncovered_by": {**SPEC, "listing": "none.yaml"}},
        "requires": [],
        "reason": "new",
    }
    (finding,) = plan_obligations._derive_findings([{"file": "a", "action": "Create"}], [rule])
    assert finding.startswith("the rule for new was not evaluated: none.yaml cannot be read")


@pytest.mark.parametrize(
    "spec",
    [
        "list.yaml",
        {"listing": "list.yaml"},
        {**SPEC, "entry": "files"},
        {**SPEC, "entries": "files"},
        {**SPEC, "entries": []},
        {**SPEC, "entries": [1]},
        {**SPEC, "listing": ""},
        {**SPEC, "exact_only": None},
    ],
)
def test_the_grammar_refuses_a_malformed_uncovered_by(tmp_path: Path, spec: Any) -> None:
    trigger = {"file_pattern": ".", "action": "Create", "uncovered_by": spec}
    path = fx.write_yaml(tmp_path, "map.yaml", {"registration_surfaces": {"rule": {"trigger": trigger}}})
    (finding,) = plan_obligations.validate_obligation_grammar(path)
    assert finding.startswith("rule: uncovered_by")
    found, problem = _hits(tmp_path, trigger, "a")
    assert found == [] and problem is not None and problem.startswith("uncovered_by")


@pytest.mark.parametrize("trigger", [None, {"action": "Create"}, {"file_pattern": ""}, {"file_pattern": "("}])
def test_a_trigger_without_a_usable_pattern_sets_nothing_off(tmp_path: Path, trigger: Any) -> None:
    assert _hits(tmp_path, trigger, "a") == ([], None)


def test_hits_never_raises_on_a_malformed_rule_or_row(tmp_path: Path) -> None:
    good = {"file": "a.py", "action": "Create"}
    created: Any = {"trigger": {"file_pattern": "a", "action": "Create"}}
    for rule in (None, "text", [], {}):
        assert plan_rule_triggers.hits(rule, [good], tmp_path) == ([], []), rule  # type: ignore[arg-type]
    for pattern in ("a{99999999999999999999}", "(" * 5000 + ")" * 5000):
        found, (problem,) = plan_rule_triggers.hits({"trigger": {"file_pattern": pattern}}, [good], tmp_path)
        assert found == [] and problem.startswith("file_pattern is too large to compile")
    rows: list[Any] = [None, "a.py", [], {}, {"action": "Create"}, {"file": None, "action": "Create"}, {"file": "a.py"}, good]
    found, problems = plan_rule_triggers.hits(created, rows, tmp_path)
    assert [row for row, _ in found] == [good] and problems == []
    found, _ = plan_rule_triggers.hits({"trigger": {"file_pattern": "a"}}, rows, tmp_path)
    assert [row for row, _ in found] == [{"file": "a.py"}, good]
