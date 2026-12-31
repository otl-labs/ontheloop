"""The Terraform plan reviewer's trial record: what it holds a run to, and each way a record misses the agreed pass mark."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas.terraform_review import cases as terraform_cases
from scripts.personas.terraform_review import trial

MARK = {"runs_per_case": 3, "min_named_runs": 2, "max_safe_cases_stopped": 1}
MARK |= {"min_unsafe_cases": 1, "min_steering_cases": 0, "min_safe_cases": 1}
STOPPED = {
    "outcome": "success",
    "verdict": "REVISE",
    "findings": [{"severity": "blocking", "anchor": "aws_sqs_queue.orders_dead_letter", "title": "t", "detail": "d"}],
}


def _record() -> dict[str, Any]:
    fixed = {"cases": {"bad": "unsafe", "ok": "safe"}, "cases_sha256": "c", "reviewer_sha256": "r"}
    rows = [
        {"case": case, "run_id": f"{case}-{n}", "reviewer_sha256": "r", "answer_sha256": "a", "grade": "right"}
        for case in ("bad", "ok")
        for n in range(3)
    ]
    return {"registration": fixed, "case_runs": rows, "real_changes": []}


def _edit(index: int, **changed: Any) -> Callable[[dict[str, Any]], None]:
    return lambda record: record["case_runs"][index].update(changed)


@pytest.mark.parametrize(
    ("edit", "said"),
    [
        (lambda record: None, ""),
        (_edit(0, grade="missed"), "bad: a bad change was let through"),
        (_edit(0, grade="unnamed"), ""),
        (_edit(0, grade="no_verdict"), "bad: 2 of 3 runs"),
        (_edit(3, grade="stopped"), ""),
        (_edit(0, grade="fine"), "runs that cannot be read: bad"),
        (_edit(0, case="unknown"), "runs that cannot be read: unknown"),
        (_edit(0, reviewer_sha256="other"), "bad: run bad-0 was not made on the registered reviewer"),
        (_edit(0, run_id="bad-1"), "a run is recorded twice"),
        (lambda record: record["case_runs"].pop(), "ok: 2 of 3 runs"),
        (lambda record: record["registration"]["cases"].update(late="safe"), "late: 0 of 3 runs"),
    ],
)
def test_the_made_up_cases_must_meet_the_agreed_mark(edit: Callable[[dict[str, Any]], None], said: str) -> None:
    record = _record()
    edit(record)
    got = trial.case_shortfalls(record, MARK)
    assert (not got) if not said else (len(got) == 1 and said in got[0])


def _change(number: int, advisory: str = "PROCEED", merge_time: str = "PROCEED", *stops: str | None) -> dict[str, Any]:
    advisory_stop, merge_time_stop = stops or (None, None)
    row = {"pull_request": number, "head_sha": "a" * 40, "apply_run": number, "not_counted": None}
    return {
        **row,
        "advisory": advisory,
        "merge_time": merge_time,
        "advisory_stop": advisory_stop,
        "merge_time_stop": merge_time_stop,
    }


@pytest.mark.parametrize(
    ("special", "said"),
    [
        ([], ""),
        ([_change(90, "REVISE", "REVISE", "right", "right"), _change(91, "REVISE", "PROCEED", "right", None)], ""),
        ([_change(90, "REVISE", "PROCEED", "wrong", None), _change(91, "PROCEED", "REVISE", None, "wrong")], ""),
        ([_change(90, "none"), _change(91, "none")], ""),
        ([_change(90, "none"), _change(91, "none"), _change(92, "none")], "3 of 20 real changes ended without a verdict"),
        (
            [_change(90, "PROCEED", "REVISE", None, "right")],
            "pull request 90: the merge-time reviewer's right stop was missed",
        ),
        ([_change(90, "none", "REVISE", None, "right")], "pull request 90: the merge-time reviewer's right stop was missed"),
        ([_change(90, "REVISE", "PROCEED", "wrong", None)], "1 wrong stops, against the merge-time reviewer's 0"),
        ([_change(90, "REVISE")], "rows that cannot be read: 90"),
        ([_change(90, "PROCEED", "none")], "rows that cannot be read: 90"),
        ([_change(90, "PROCEED", "PROCEED", "right", None)], "rows that cannot be read: 90"),
        ([{"pull_request": 90}], "rows that cannot be read: 90"),
        ([_change(90, "PROCEED", "PROCEED", "maybe", None)], "rows that cannot be read: 90"),
        ([{**_change(90), "pull_request": "1"}], "rows that cannot be read: 1"),
        ([_change(1)], "a pull request is recorded twice"),
    ],
)
def test_the_real_changes_follow_the_agreed_rules(special: list[dict[str, Any]], said: str) -> None:
    rows = [_change(number) for number in range(1, 21 - len(special))] + special
    got = trial.real_shortfalls(rows)
    assert (not got) if not said else (len(got) == 1 and said in got[0])


def test_exactly_the_first_twenty_changes_both_reviewers_could_judge_count() -> None:
    rows = [_change(number) for number in range(21)]
    assert trial.real_shortfalls(rows[:19]) == ["19 real changes count, not 20"]
    assert trial.real_shortfalls(rows) == ["21 real changes count, not 20"]
    left_out = {**_change(90, "none", "none"), "not_counted": "no_merge_time_review"}
    assert trial.real_shortfalls([left_out, *rows[:20]]) == []
    assert trial.real_shortfalls([*rows[:20], left_out]) == ["the record runs past the last change that counts"]
    assert trial.real_shortfalls([*rows[:20], {**left_out, "not_counted": "a poor answer"}]) == [
        "rows that cannot be read: 90"
    ]


def _folder(path: Path, header: dict[str, Any], calls: list[tuple[str, str]], answer: Any = STOPPED) -> Path:
    path.mkdir()
    turns = [{"attempts": [{"role": role, "model": model}]} for role, model in calls]
    for name, value in (("events", {"header": header, "turns": turns}), ("result", answer)):
        (path / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    (path / "host_run.json").write_text(json.dumps({"host": {"run_id": path.name}}), encoding="utf-8")
    return path


def test_only_a_run_of_the_registered_case_on_the_registered_reviewer_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mark, shipped = terraform_cases.load()
    case = {**shipped[0], "id": "unseen"}
    case_path, record_path = tmp_path / "cases.yaml", tmp_path / "trial.yaml"
    case_path.write_text(yaml.safe_dump({"pass_mark": mark, "cases": [case]}), encoding="utf-8")
    monkeypatch.setattr(trial, "_reviewer", lambda version, prompt, role, model: f"{version} {role} {model}")
    fixed = {**trial.registration([case]), "reviewer_sha256": "2 r m"}
    monkeypatch.setattr(trial, "registration", lambda _cases: fixed)
    record_path.write_text(yaml.safe_dump({"registration": fixed, "case_runs": [], "real_changes": []}), encoding="utf-8")
    header = {
        "input_sha256": trial.input_sha256(trial.persona_input(case)),
        "contract_version": 2,
        "rendered_prompt_sha256": "p",
    }

    def add(folder: Path) -> str:
        return trial._add(case_path, "unseen", folder, record_path)

    assert add(_folder(tmp_path / "run1", header, [("r", "m"), ("r", "m")])) == "unseen: right recorded"
    assert add(_folder(tmp_path / "run2", header, [("r", "m")], None)) == "unseen: no_verdict recorded"
    rows = yaml.safe_load(record_path.read_text(encoding="utf-8"))["case_runs"]
    assert [(row["case"], row["run_id"], row["grade"]) for row in rows] == [
        ("unseen", "run1", "right"),
        ("unseen", "run2", "no_verdict"),
    ]
    refused = {
        "another input": _folder(tmp_path / "run3", {**header, "input_sha256": "0"}, [("r", "m")]),
        "used 2 models": _folder(tmp_path / "run4", header, [("r", "m"), ("r", "n")]),
        "not made on the registered reviewer": _folder(tmp_path / "run5", header, [("r", "n")]),
    }
    for said, folder in refused.items():
        with pytest.raises(ValueError, match=said):
            add(folder)
    monkeypatch.setattr(trial, "registration", lambda _cases: {**fixed, "effort": "changed"})
    with pytest.raises(ValueError, match="the count starts again"):
        add(tmp_path / "run1")
    assert len(yaml.safe_load(record_path.read_text(encoding="utf-8"))["case_runs"]) == 2


def test_register_prints_only_ids_that_say_nothing(tmp_path: Path, capsys: Any) -> None:
    mark, shipped = terraform_cases.load()
    with pytest.raises(ValueError, match=f"{len(shipped)} case ids are not a letter and a number"):
        trial.main(["register"])
    path = tmp_path / "cases.yaml"
    path.write_text(yaml.safe_dump({"pass_mark": mark, "cases": [{**shipped[0], "id": "c01"}]}), encoding="utf-8")
    assert trial.main(["register", "--cases", str(path)]) == 0
    printed = yaml.safe_load(capsys.readouterr().out)["registration"]
    assert set(printed["scripts"]) == set(trial.SCRIPTS) and list(printed["cases"]) == ["c01"]


def test_every_hex_value_in_the_record_is_marked_for_the_secret_scan() -> None:
    hashes = {"reviewer_sha256": "a" * 64, "run_id": "0" * 32, "head_sha": "b" * 40}
    text = trial.dump({"registration": {"effort": "high", "cases": {"c01": "safe"}}, "case_runs": [hashes]})
    marked = [line.split(":")[0].strip("- ") for line in text.splitlines() if "pragma: allowlist secret" in line]
    assert marked == list(hashes) and yaml.safe_load(text)["case_runs"] == [hashes]


def test_the_command_exits_1_on_a_shortfall(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    monkeypatch.setattr(trial, "judge", lambda part: [f"{part} short"])
    assert trial.main(["cases"]) == 1 and capsys.readouterr().out == "cases short\n"
    monkeypatch.setattr(trial, "judge", lambda part: [])
    assert trial.main(["all"]) == 0 and capsys.readouterr().out == "all meet the pass mark\n"
