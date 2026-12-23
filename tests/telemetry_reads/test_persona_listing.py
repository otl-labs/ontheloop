"""Mirror tests for scripts/telemetry_reads/persona_listing.py, through the telemetry_content CLI, with local fakes."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest

from scripts import telemetry_content as cli
from scripts.telemetry_reads import persona_listing
from src.common.ducklake_reader_client import ResponseTooLargeError

pytestmark = pytest.mark.unit

HEAD_A, HEAD_B = "a" * 40, "b" * 40


class Github:
    def __init__(self, runs: list[dict[str, Any]], status: int = 200) -> None:
        self.runs, self.status = runs, status

    def __call__(self, path: str) -> tuple[int, bytes]:
        if "/pulls/" in path:
            body: Any = {
                "head": {"ref": "f", "repo": {"full_name": "otl-labs/ontheloop"}},
                "created_at": "2026-10-01T10:00:00Z",
                "closed_at": "2026-10-02T10:00:00Z",
            }
        elif "/activity" in path:
            body = [{"timestamp": t, "after": sha} for t, sha in (("2026-10-01T09:00:00Z", HEAD_A), (_LATER, HEAD_B))]
        else:
            day = path.split("created=")[1].split("&")[0]
            chunk = [r for r in self.runs if r["created_at"].startswith(day)]
            body = {"workflow_runs": chunk, "total_count": len(chunk)}
        return self.status, json.dumps(body).encode()


_LATER = "2026-10-01T12:00:00Z"


def _gh_run(run_id: int, sha: str, day: str) -> dict[str, Any]:
    return {
        "id": run_id,
        "run_attempt": 1,
        "conclusion": "failure",
        "event": "workflow_run",
        "head_branch": "main",
        "display_title": f"persona-verdict pull_request {sha}",
        "created_at": f"{day}T13:00:00Z",
        "updated_at": f"{day}T13:10:00Z",
    }


GITHUB = Github([_gh_run(11, HEAD_A, "2026-10-01"), _gh_run(22, HEAD_B, "2026-10-02")])


class Lister:
    def __init__(self, refused: str | None = None) -> None:
        self.refused, self.calls = refused, []

    def named(self, verb: str, **p: Any) -> list[dict[str, Any]]:
        self.calls.append((p["persona"], p["day_from"], p["day_to"]))
        if p["day_from"] == self.refused:
            raise ResponseTooLargeError("named_read", "big", None)
        rows = [("R1", "2026-10-01", "11"), ("R9", "2026-10-01", "99")]
        return [_row(run_id, day, ci) for run_id, day, ci in rows if day == p["day_from"]]


def _row(run_id: str, day: str, ci: str) -> dict[str, Any]:
    return {
        "persona": "plan-critique",
        "producer": "litellm",
        "model": "m",
        "agent_run_id": run_id,
        "session_id": f"S{run_id}",
        "session_started_at": f"{day}T13:00:00+00:00",
        "branch": None,
        "host_run_ref": f"gha:{ci}",
        "workflow_run_id": int(ci),
        "opened_at": None,
        "outcome": "success",
        "model_call_count": 1,
        "tokens_input_total": 1,
        "tokens_output_total": 1,
        "transcript_row_count": 0,
        "derivation_conflicted": False,
    }


def _cli(argv: list[str], lister: Lister, get: Any = GITHUB) -> tuple[int, str]:
    out = io.StringIO()
    code = cli.main(["persona", "plan-critique", "--pr", "7", *argv], reader=object(), out=out, lister=lister, get=get)
    return code, out.getvalue()


@pytest.mark.parametrize("mode", [[], ["--counts"], ["--read"], ["--search", "x"]])
def test_persona_pr_prints_coverage_in_every_mode(mode: list[str]) -> None:
    code, out = _cli(mode, Lister())
    assert code == 0
    assert out.splitlines()[:5] == [
        "head aaaaaaaaaaaa runs=1 rows=1",
        "head bbbbbbbbbbbb runs=1 rows=0",
        "  no row: run 22/1 conclusion=failure",
        "pr 7 heads=2 runs=2 rows=1",
        persona_listing.IN_SESSION_NOTE,
    ]
    assert "R9" not in out


def test_persona_pr_flag_rules(capsys: pytest.CaptureFixture[str]) -> None:
    bad = [
        ["plan-critique", "--from", "2026-10-01"],
        ["plan-critique"],
        ["plan-critique", "--pr", "7", "--to", "2026-10-01"],
        ["plan-critique", "--pr", "7", "--producer", "claude_code"],
        ["all", "--pr", "7"],
        ["plan-critique", "--pr", "0"],
    ]
    for argv in bad:
        with pytest.raises(SystemExit) as caught:
            cli.main(["persona", *argv], reader=object(), lister=Lister())
        assert caught.value.code == 2
    capsys.readouterr()
    code, out = _cli(["--from", "2026-10-01", "--to", "2026-10-01"], Lister())
    assert code == 0 and "runs=2" not in out
    assert "runs created outside 2026-10-01..2026-10-01 were not looked for" in out


def test_persona_pr_reads_one_day_per_call_and_stops_on_a_refused_day(capsys: pytest.CaptureFixture[str]) -> None:
    lister = Lister()
    assert _cli([], lister)[0] == 0
    assert lister.calls == [("plan-critique", d, d) for d in ("2026-10-01", "2026-10-02")]
    refused = Lister(refused="2026-10-01")
    code, out = _cli([], refused)
    assert code == 1 and out == "" and len(refused.calls) == 1
    assert "error_type=ResponseTooLargeError" in capsys.readouterr().err
    code, out = _cli([], Lister(), Github([], status=404))
    assert code == 1 and out == "" and "error: http_404" in capsys.readouterr().err
