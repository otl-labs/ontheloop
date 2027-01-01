"""Making a closing list from stored recs, and which of its recs may close after the review."""

from __future__ import annotations

import json
import runpy
from pathlib import Path
from typing import Any

import pytest

from scripts.closing_list import document, make
from scripts.ops_portal import closure_verdict

DAY = "2027-01-04"
REL = f"{document.folder()}{DAY}.yaml"


def stored(rec: str, **over: Any) -> dict[str, Any]:
    row = {"id": rec, "status": "open", "priority": "Low", "title": "Tidy the widget", "file": "a.py", "context": "Untidy."}
    return {**row, "acceptance": None, "tags": ["platform"], **over}


@pytest.fixture
def warehouse(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, dict[str, Any]]:
    rows = {r: stored(r) for r in ("rec-10", "rec-11", "rec-20")}

    def fetch(_reader: Any, ids: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
        return [rows[i] for i in ids if i in rows], [i for i in ids if i not in rows]

    monkeypatch.setattr(make, "fetch_recs_by_ids", fetch)
    monkeypatch.setattr(make.paths, "current", lambda: type("P", (), {"project_root": tmp_path})())
    return rows


def run(*args: str) -> int:
    return make.main(list(args), reader=object())


def test_make_writes_the_stored_text(warehouse: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    assert run("make", "--date", DAY, "--rec", "rec-10=done", "--rec", "rec-11=duplicate:rec-20") == 0
    doc = document.parse((tmp_path / REL).read_text(encoding="utf-8"), DAY)
    assert [r["id"] for r in doc["recs"]] == ["rec-10", "rec-11"]
    assert doc["recs"][0]["context"] == "Untidy." and doc["recs"][1]["other"]["id"] == "rec-20"


@pytest.mark.parametrize(
    ("over", "said"),
    [
        ({"status": "closed"}, "its status is closed"),
        ({"priority": "High"}, "priority High"),
        ({"tags": ["awaiting-proof"]}, "awaiting-proof"),
        ({"context": "A credential is shown."}, "security work"),
        ({"context": "Account " + "1234" + "56789012" + " owns it."}, "may not be public"),
    ],
)
def test_make_refuses_the_whole_list(
    warehouse: dict[str, dict[str, Any]], tmp_path: Path, capsys: pytest.CaptureFixture[str], over: dict[str, Any], said: str
) -> None:
    warehouse["rec-10"].update(over)
    assert run("make", "--date", DAY, "--rec", "rec-11=done", "--rec", "rec-10=done") == 1
    assert said in capsys.readouterr().err and not (tmp_path / REL).exists()


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (["rec-99=done"], "holds no rec-99"),
        (["rec-10=done", "rec-10=done"], "named twice"),
        (["rec-10=finished"], "claim 'finished'"),
    ],
)
def test_make_refuses_a_wrong_request(
    warehouse: dict[str, dict[str, Any]], capsys: pytest.CaptureFixture[str], args: list[str], said: str
) -> None:
    assert run("make", "--date", DAY, *[a for r in args for a in ("--rec", r)]) == 1
    assert said in capsys.readouterr().err


def test_make_never_replaces_a_list(warehouse: dict[str, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("make", "--date", DAY, "--rec", "rec-10=done") == 0
    assert run("make", "--date", DAY, "--rec", "rec-11=done") == 1
    assert "exists already" in capsys.readouterr().err


APP = 7


def _check(
    answers: dict[str, str], rel: str = REL, app: int = APP, conclusion: str = "success", ident: int = 1
) -> dict[str, Any]:
    line = json.dumps({"list": rel, "answers": answers})
    text = f"<!-- persona-verdict v1 {{}} -->\n<!-- persona-verdict-answers v1 {line} -->\n```text\nx\n```\n"
    output = {"title": "verdict PROCEED" if conclusion == "success" else "verdict REVISE", "text": text}
    return {"id": ident, "app": {"id": app}, "status": "completed", "conclusion": conclusion, "output": output}


def _ready(monkeypatch: pytest.MonkeyPatch, *checks: dict[str, Any]) -> int:
    def get(path: str, _token: str | None) -> dict[str, Any]:
        if path.endswith("/pulls/5"):
            return {"head": {"sha": "a" * 40}}
        assert f"/commits/{'a' * 40}/check-runs?check_name=persona-verdict/closing_list_reviewer&" in path
        return {"total_count": len(checks), "check_runs": list(checks)}

    monkeypatch.setattr(make.resolve_pr, "get_json", get)
    monkeypatch.setattr(make.findings_read, "verdict_app_id", lambda: APP)
    return run("ready", "--list", REL, "--change", "5", "--approval", "https://github.com/o/r/pull/5#pullrequestreview-2")


def test_ready_prints_a_close_only_for_an_unchanged_rec_answered_close(
    warehouse: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    warehouse["rec-12"] = stored("rec-12")
    run("make", "--date", DAY, *"--rec rec-10=done --rec rec-11=duplicate:rec-20 --rec rec-12=done".split())
    warehouse["rec-12"]["context"] = "Untidy, and slow."
    capsys.readouterr()
    assert _ready(monkeypatch, _check({"rec-10": "needs_new_test", "rec-11": "close", "rec-12": "close"})) == 0
    out = capsys.readouterr().out.splitlines()
    assert len([line for line in out if "--update-rec" in line]) == 1
    assert "--update-rec rec-11 --status superseded --closure-verdict duplicate --closure-approval-ref 'https" in out[0]
    assert "stays open: rec-10: needs_new_test" in out
    assert "stays open: rec-12: its context changed since the list was made" in out
    assert out[-1] == "1 to close, 2 stay open"


def test_ready_leaves_out_a_rec_that_may_no_longer_close(
    warehouse: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run("make", "--date", DAY, "--rec", "rec-10=done", "--rec", "rec-11=done")
    warehouse["rec-10"]["status"] = "closed"
    warehouse["rec-11"]["tags"] = ["paused"]
    assert _ready(monkeypatch, _check({"rec-10": "close", "rec-11": "close"})) == 0
    out = capsys.readouterr().out
    assert "--update-rec" not in out and "its status is closed" in out and "the tag paused" in out


def test_ready_leaves_out_a_duplicate_whose_other_rec_changed(warehouse: dict[str, dict[str, Any]]) -> None:
    doc = document.parse(make.make(DAY, {"rec-10": ("duplicate", "rec-20")}, object()), DAY)
    assert len(make.ready(doc, {"rec-10": "close"}, "ref", object())[0]) == 1
    warehouse["rec-20"]["status"] = "closed"
    assert make.ready(doc, {"rec-10": "close"}, "ref", object()) == ([], ["rec-10: rec-20 changed since the list was made"])


def test_ready_refuses_answers_for_another_list(
    warehouse: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run("make", "--date", DAY, "--rec", "rec-10=done")
    assert _ready(monkeypatch, _check({"rec-10": "close"}, rel="docs/plans/closing-lists/2027-01-11.yaml")) == 1
    assert "holds no answers for" in capsys.readouterr().err


@pytest.mark.parametrize(
    "checks",
    [
        [],
        [_check({"rec-10": "close"}, app=8)],
        [_check({"rec-10": "close"}, conclusion="failure")],
        [_check({"rec-10": "close"}, conclusion="failure"), _check({"rec-10": "close"}, ident=2)],
    ],
    ids=["no check", "another app's", "failed", "failed, then judged again"],
)
def test_ready_takes_answers_only_from_the_verdict_apps_passed_check(
    checks: list[dict[str, Any]],
    warehouse: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run("make", "--date", DAY, "--rec", "rec-10=done")
    capsys.readouterr()
    assert _ready(monkeypatch, *checks) == 1
    printed = capsys.readouterr()
    assert not printed.out and "has no passed persona-verdict/closing_list_reviewer check" in printed.err


def test_every_claim_closes_under_a_verdict_the_portal_takes() -> None:
    claims = document.rules()["shape"]["claims"]
    assert {c for c, row in claims.items() if row["closes_as"]["status"] == "superseded"} == set(document.NEEDS_OTHER)
    for row in claims.values():
        status, verdict = row["closes_as"]["status"], row["closes_as"]["verdict"]
        assert verdict in closure_verdict.close_verdicts()
        assert closure_verdict.cli_close_basis("rec-1", status, "x", verdict, None, "https://github.com/o/r").update_kwargs


def test_the_module_runs_main(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("sys.argv", ["closing_list", "--help"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module("scripts.closing_list", run_name="__main__")
    assert done.value.code == 0 and "make" in capsys.readouterr().out
