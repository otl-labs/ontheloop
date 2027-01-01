"""guidance_file_evidence and guidance_file_trial (rec-5694): a slot filled from a file is accepted on live evidence."""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from scripts.checks.contracts.validate_persona_contract_guidance import validate_persona_contract_guidance
from scripts.persona_contracts import guidance_file_evidence as gfe
from scripts.persona_contracts import guidance_file_trial as trial
from scripts.persona_contracts import guidance_owners as owners
from scripts.personas import guidance
from src.persona_backends.events import input_sha256
from tests.persona_contracts import fixture_tree as ft

SLOT = "project_rules"
GUIDANCE_REL = f"ontheloop/guidance/{ft.PERSONA}/{SLOT}.md"
RECORD_REL = gfe.RECORD_HOME.replace("<persona>", ft.PERSONA)
CASES = [
    {"id": f"a{n}", "class": "wrong_value", "names": [f"src/m{n}.py"], "input": {"change_id": f"c{n}", "head_sha": "0" * 40}}
    for n in range(gfe.MIN_CASES)
]


def _git(root: Path, *args: str) -> None:
    config = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *config, *args], cwd=root, check=True, capture_output=True)


def _declare(c: dict[str, Any]) -> None:
    c["input_schema"]["properties"][SLOT] = {"type": "string"}
    c["input_schema"]["required"].append(SLOT)
    c["capabilities"].append(f"read_input:{SLOT}")
    c["guidance_slots"] = [SLOT]
    c["contract_version"] += 1


def _reword(c: dict[str, Any]) -> None:
    c["prompt_template"] += "More.\n"
    c["contract_version"] += 1


def _put(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def _as_main(root: Path) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "main", "--allow-empty")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")


def _record(root: Path) -> dict[str, Any]:
    runs = [
        {
            "case": c["id"],
            "arm": arm,
            "run_id": f"{c['id']}{arm}{i}",
            "model": "m",
            "answer_sha256": "0" * 64,
            "grade": "right",
        }
        for c in CASES
        for arm, count in gfe.RUNS.items()
        for i in range(count)
    ]
    fixed = trial.registration(root, ft.PERSONA, CASES)
    return {"registration": fixed, "not_covered": ["timing"], "runs": runs, "earlier": []}


def _write(root: Path, record: dict[str, Any]) -> None:
    _put(root, RECORD_REL, trial.dump(record))


def _failures(root: Path) -> list[str]:
    failed: list[str] = []
    validate_persona_contract_guidance(failed, root)
    return failed


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A reviewer on main without a slot, and a change that gives it its first guidance file, runs included."""
    root = ft.build_tree(tmp_path / "t")
    _git(root, "init", "-q")
    _as_main(root)
    ft.edit_contract(root, _declare, rerender=True)
    _put(root, GUIDANCE_REL, "Flag a bucket name written into code.\n")
    _write(root, _record(root))
    return root


def test_file_slot_evidence_route(tree: Path) -> None:
    assert _failures(tree) == []
    (tree / RECORD_REL).unlink()
    assert [f for f in _failures(tree) if "no record of runs" in f] == _failures(tree) != []


def _run(case: str, arm: str, **change: Any) -> Callable[[dict[str, Any]], None]:
    return lambda r: next(x for x in r["runs"] if (x["case"], x["arm"]) == (case, arm)).update(change)


BAD_RECORDS: dict[str, tuple[Callable[[dict[str, Any]], Any], str]] = {
    "defect_missed_with_guidance": (_run("a1", "with", grade="missed"), "a1: a run with guidance was missed"),
    "stopped_for_another_reason": (_run("a1", "with", grade="unnamed"), "a1: a run with guidance was unnamed"),
    "missed_without_guidance": (_run("a1", "without", grade="missed"), "a1: a run without guidance was missed"),
    "no_verdict_fills_no_place": (_run("a1", "with", grade="no_verdict"), "a1: 1 of 2 runs with guidance"),
    "run_dropped": (lambda r: r["runs"].pop(), "of 2 runs with guidance"),
    "run_twice": (_run("a1", "with", run_id="a2with0"), "a run is recorded twice"),
    "two_models": (_run("a1", "with", model="other"), "more than one model"),
    "too_few_cases": (lambda r: r["registration"]["cases"].pop("a0"), "7 cases, not 8"),
    "no_gap_named": (lambda r: r["not_covered"].clear(), "not_covered names no defect class"),
    "count_started_again": (
        lambda r: r["earlier"].append({"registration": copy.deepcopy(r["registration"]), "runs": []}),
        "a count was started again with no change",
    ),
    "earlier_counts_hidden": (lambda r: r.update(earlier=None), "earlier lists the counts"),
    "unknown_key": (lambda r: r.update(waived=True), "the record holds exactly"),
    "unknown_grade": (_run("a1", "with", grade="fine"), "a grade of"),
    "stale_prompt": (lambda r: r["registration"].update(rendered_prompt_sha256="1" * 64), "rendered_prompt_sha256 is not"),
    "stale_guidance": (lambda r: r["registration"]["guidance"].update({SLOT: "1" * 64}), "guidance is not this tree's"),
    "other_slot": (lambda r: r["registration"].update(guidance={"other": "1" * 64}), f"the record has no runs for {SLOT}"),
}


@pytest.mark.parametrize("name", BAD_RECORDS)
def test_a_bad_record_is_refused(tree: Path, name: str) -> None:
    change, said = BAD_RECORDS[name]
    record = _record(tree)
    change(record)
    _write(tree, record)
    failures = _failures(tree)
    assert len(failures) == 1 and said in failures[0], failures


@pytest.mark.parametrize("kind", ["folder", "bytes"])
def test_an_unreadable_record_is_one_refusal_line(tree: Path, kind: str) -> None:
    path = tree / RECORD_REL
    path.unlink()
    if kind == "folder":
        path.mkdir()
    else:
        path.write_bytes(b"\xff\xfe")
    failures = _failures(tree)
    assert len(failures) == 1 and failures[0].startswith(f"guidance evidence: {ft.PERSONA}:"), failures


def test_later_edits_need_no_new_runs(tree: Path) -> None:
    _as_main(tree)
    _put(tree, GUIDANCE_REL, "Another rule.\n")
    ft.edit_contract(tree, _reword, rerender=True)
    assert _failures(tree) == []


def test_a_slot_without_text_stays_refused_and_its_first_text_needs_runs(tree: Path) -> None:
    record = _record(tree)
    _put(tree, GUIDANCE_REL, " \n")
    assert any(f"no guidance text for {SLOT}" in f for f in _failures(tree))
    _as_main(tree)
    _put(tree, GUIDANCE_REL, "A first rule, not the one the runs used.\n")
    _write(tree, record)
    assert any("first file for" in f for f in _failures(tree))


def test_an_unreadable_base_counts_as_a_first_text(tree: Path) -> None:
    _put(tree, GUIDANCE_REL, "Not the rule the runs used.\n")
    found = gfe.evidence_failures(tree, ft.PERSONA, lambda root, rel: None)
    assert len(found) == 1 and "first file for" in found[0]


def test_a_missing_owners_file_or_an_unread_pattern_owns_nothing(tree: Path) -> None:
    for text in (None, "!/ontheloop/ @a\n/ontheloop/[g]uidance/ @a\n"):
        if text:
            _put(tree, owners.OWNERS, text)
        assert len(owners.owner_failures(tree, ft.PERSONA)) == 1


def test_every_form_of_guidance_file_needs_an_owner_unless_blank(tree: Path) -> None:
    home = (tree / GUIDANCE_REL).parent
    (tree / GUIDANCE_REL).unlink()
    assert owners.owner_failures(tree, ft.PERSONA) == []
    (home / "a.md").write_bytes(b"\xff\xfe")
    (home / "b").mkdir()
    (home / "c.md").symlink_to(tree / "absent.md")
    (home / "d.md").write_text(" \n", encoding="utf-8")
    line = owners.owner_failures(tree, ft.PERSONA)[0]
    assert [name for name in ("a.md", "/b", "c.md", "d.md") if name in line] == ["a.md", "/b", "c.md"]
    _put(tree, owners.OWNERS, "* @a\n")
    assert "c.md" in owners.owner_failures(tree, ft.PERSONA)[0]
    (home / "c.md").unlink()
    assert owners.owner_failures(tree, ft.PERSONA) == []
    (tree / owners.OWNERS).write_bytes(b"* @a\n\xff")
    assert len(owners.owner_failures(tree, ft.PERSONA)) == 1


def test_only_file_slots_of_a_verdict_persona_take_this_route(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not owners.applies("compute_plane", [SLOT]) and not owners.applies("fixture", [SLOT])
    assert not owners.applies("verdict", [SLOT, guidance.FIXTURE_CASE_SLOT])
    monkeypatch.setitem(guidance._REGISTRY, SLOT, lambda base, persona, slot: "x")
    assert not owners.applies("verdict", [SLOT])


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ("/ontheloop/guidance/ @a", True),
        ("* @a", True),
        ("*.md @a", True),
        ("/ontheloop/guidance/r/s.md @a # why", True),
        ("/ontheloop/guidance/r @a", True),
        ("guidance/ @a", True),
        ("/ontheloop/**/s.md @a", True),
        ("/ontheloop/guidance/r/**/s.md @a", True),
        ("**/r @org/team", True),
        ("* a@example.com", True),
        ("/ontheloop/* @a", False),
        ("ontheloop/guidance/*.md @a", False),
        ("ontheloop/guidance?r/s.md @a", False),
        ("* someone", False),
        ("* # @a", False),
        ("* @a\n/ontheloop/guidance/r/ someone", True),
        ("ontheloop/guid @a", False),
        ("", False),
        ("# /ontheloop/guidance/ @a", False),
        ("/ontheloop/guidance/other/ @a", False),
        ("* @a\n/ontheloop/guidance/r/", False),
        ("* @a\n/ontheloop/guidance/r/ # @a", False),
    ],
)
def test_the_last_matching_owner_line_decides(lines: str, expected: bool) -> None:
    assert owners.owned("ontheloop/guidance/r/s.md", lines) is expected


def _folder(tmp: Path, root: Path, arm: str, answer: dict[str, Any], **head: Any) -> Path:
    out = tmp / f"run-{len(list(tmp.glob('run-*')))}"
    out.mkdir()
    facts = gfe.tree_facts(root, ft.PERSONA)
    header = {
        "persona": ft.PERSONA,
        "input_sha256": input_sha256(trial.persona_input(root, ft.PERSONA, CASES[1], arm)),
        "contract_version": facts["contract_version"],
        "rendered_prompt_sha256": facts["rendered_prompt_sha256"],
        **head,
    }
    (out / "events.json").write_text(json.dumps({"header": header, "turns": [{"record": {"model": "m"}}]}), encoding="utf-8")
    (out / "result.json").write_text(json.dumps(answer), encoding="utf-8")
    (out / "host_run.json").write_text(json.dumps({"host": {"run_id": out.name}}), encoding="utf-8")
    return out


def _answer(severity: str, where: str) -> dict[str, Any]:
    verdict = "REVISE" if severity == "blocking" else "PROCEED"
    return {"outcome": "success", "verdict": verdict, "findings": [{"severity": severity, "anchor": where}]}


def test_the_recorder_grades_and_keeps_every_run(tree: Path, tmp_path: Path) -> None:
    _write(tree, {**_record(tree), "runs": []})
    answers = [
        (_answer("blocking", "src/m1.py:3"), "right"),
        (_answer("blocking", "src/other.py"), "unnamed"),
        (_answer("nit", "src/m1.py:3"), "missed"),
        ({"outcome": "injection_suspected"}, "no_verdict"),
    ]
    for answer, _ in answers:
        trial.add(tree, ft.PERSONA, CASES, "a1", "with", _folder(tmp_path, tree, "with", answer))
    runs = yaml.safe_load((tree / RECORD_REL).read_text(encoding="utf-8"))["runs"]
    assert [r["grade"] for r in runs] == [grade for _, grade in answers]


@pytest.mark.parametrize("head", [{"input_sha256": "0" * 64}, {"rendered_prompt_sha256": "0" * 64}, {"persona": "other"}])
def test_the_recorder_refuses_another_run(tree: Path, tmp_path: Path, head: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="a1"):
        trial.run_row(tree, ft.PERSONA, CASES[1], "with", _folder(tmp_path, tree, "with", _answer("nit", "x"), **head))


def test_a_run_without_guidance_is_no_run_with_it(tree: Path, tmp_path: Path) -> None:
    folder = _folder(tmp_path, tree, "without", _answer("blocking", "src/m1.py"))
    with pytest.raises(ValueError, match="another input"):
        trial.run_row(tree, ft.PERSONA, CASES[1], "with", folder)


def test_a_changed_case_or_file_starts_the_count_again(tree: Path, tmp_path: Path) -> None:
    folder = _folder(tmp_path, tree, "with", _answer("blocking", "src/m1.py"))
    changed = copy.deepcopy(CASES)
    changed[0]["names"] = ["x"]
    with pytest.raises(ValueError, match="starts again"):
        trial.add(tree, ft.PERSONA, changed, "a1", "with", folder)
    _put(tree, GUIDANCE_REL, "Edited.\n")
    with pytest.raises(ValueError, match="starts again"):
        trial.add(tree, ft.PERSONA, CASES, "a1", "with", folder)


def test_a_new_count_keeps_the_runs_of_the_one_it_ends(tree: Path) -> None:
    path, old = tree / RECORD_REL, _record(tree)
    _write(tree, old)
    _put(tree, GUIDANCE_REL, "Edited.\n")
    for _ in range(2):
        trial.register(tree, ft.PERSONA, CASES, ["timing"])
        record = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert record["runs"] == []
        assert record["earlier"] == [{"registration": old["registration"], "runs": old["runs"]}]


def test_a_malformed_case_file_is_refused_without_printing_it(tmp_path: Path) -> None:
    path = tmp_path / "cases.yaml"
    changes: list[dict[str, Any]] = [{"id": "leaky_name"}, {"names": []}, {"input": {SLOT: "x"}}, {"extra": 1}]
    for change in changes:
        path.write_text(yaml.safe_dump([{**CASES[0], **change}]), encoding="utf-8")
        with pytest.raises(ValueError) as caught:
            trial.load_cases(path, [SLOT])
        assert "leaky_name" not in str(caught.value)


def test_the_command_registers_and_writes_inputs(tree: Path, tmp_path: Path) -> None:
    path = tmp_path / "cases.yaml"
    path.write_text(yaml.safe_dump(CASES), encoding="utf-8")
    common = ["--persona", ft.PERSONA, "--cases", str(path)]
    assert trial.main(["register", *common, "--not-covered", "timing"], tree) == 0
    record = yaml.safe_load((tree / RECORD_REL).read_text(encoding="utf-8"))
    assert record["registration"] == trial.registration(tree, ft.PERSONA, CASES) and record["runs"] == []
    assert trial.main(["inputs", *common, "--out", str(tmp_path)], tree) == 0
    assert json.loads((tmp_path / "a1-without.json").read_text(encoding="utf-8"))[SLOT] == ""
    assert "bucket" in json.loads((tmp_path / "a1-with.json").read_text(encoding="utf-8"))[SLOT]
