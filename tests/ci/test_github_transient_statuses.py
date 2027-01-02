"""The one GitHub transient status list (rec-6239): notice_digest and telemetry_send read it, neither keeps a copy."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.change_surface
from scripts.change_surface import transient
from scripts.ci import notice_digest as nd
from scripts.personas import telemetry_send as ts
from scripts.telemetry_capture.transport import Budget
from tests.personas.transcript_ingest_fakes import ingest, install, load, results_zip

REPO = Path(__file__).resolve().parents[2]
# A 4xx or 5xx status as three digits, or as a digit or class holding 4 or 5 followed by a digit class.
_STATUS_LITERAL = re.compile(r"(?<!\d)(?:[45]|\[[^\]]*[45][^\]]*\])(?:\d\d(?!\d)|\d?(?:\\d|\[))")


def _sweep() -> ts.Sweep:
    return ts.Sweep(
        "o/r", "t", REPO, {"runs": {}, "unreadable": {}}, datetime(2026, 1, 1, tzinfo=UTC), False, Budget.start(600)
    )


def _get_class(monkeypatch: pytest.MonkeyPatch, status: int) -> tuple[str, int]:
    monkeypatch.setattr(ts, "request", lambda *a, **k: (status, b"{}"))
    monkeypatch.setattr(ts.time, "sleep", lambda s: None)
    with pytest.raises(ts._Unreadable) as raised:
        _sweep().get("/x", stage="s")
    return raised.value.cls, raised.value.tries


def _gh_tries(monkeypatch: pytest.MonkeyPatch, stderr: str) -> int:
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):  # noqa: ANN001, ANN003
        calls.append(cmd)
        return SimpleNamespace(returncode=1, stdout="", stderr=stderr)

    monkeypatch.setattr(nd.subprocess, "run", fake_run)
    monkeypatch.setattr(nd, "_sleep", lambda s: None)
    with pytest.raises(RuntimeError):
        nd._gh("issue", "list")
    return len(calls)


def _literals(source: str) -> list[str]:
    """Every int in 400-599 and every string that spells such a status, docstrings aside."""
    tree = ast.parse(source)
    prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or id(node) in prose:
            continue
        if type(node.value) is int and 400 <= node.value <= 599:
            found.append(f"{node.lineno} {node.value}")
        elif isinstance(node.value, str) and _STATUS_LITERAL.search(node.value):
            found.append(f"{node.lineno} {node.value}")
    return found


def test_every_github_retry_reads_the_one_status_list(monkeypatch: pytest.MonkeyPatch) -> None:
    transient.transient_statuses.cache_clear()
    monkeypatch.setattr(
        scripts.change_surface, "transient_statuses", lambda adapter: frozenset({418}) if adapter == "github" else None
    )
    assert _gh_tries(monkeypatch, "HTTP 418 teapot") == 4
    assert _gh_tries(monkeypatch, "HTTP 504 Gateway Timeout") == 1
    assert _get_class(monkeypatch, 418) == ("http_5xx", 2)
    assert _get_class(monkeypatch, 504) == ("http_4xx", 1)
    copies = [
        f"{module}:{hit}"
        for module in ("scripts/ci/notice_digest.py", "scripts/personas/telemetry_send.py")
        for hit in _literals((REPO / module).read_text(encoding="utf-8"))
    ]
    assert copies == []


@pytest.mark.parametrize(
    "source",
    [
        "status in [502, 503]",
        "status in (502,)",
        "status in {502}",
        "frozenset([502])",
        "505 <= status < 512",
        "BAD_GATEWAY = 502",
        "re.search(r'HTTP 502', text)",
        "re.match('HTTP (502|503)', text)",
        r"re.compile(r'HTTP 5\d\d')",
        "re.fullmatch('50[0-4]', text)",
        r"PATTERN = r'[45]\d{2}'",
    ],
)
def test_status_literal_guard_covers_lists_and_searches(source: str) -> None:
    assert _literals(source)


@pytest.mark.parametrize(
    "source",
    [
        r"re.compile(r'HTTP (\d{3})\b')",
        "'[1-9][0-9]*'",
        "'http_5xx'",
        "status == 200",
        "'run 4502'",
        "def f():\n    'Retries a 502.'",
    ],
)
def test_status_literal_guard_ignores_other_numbers(source: str) -> None:
    assert _literals(source) == []


def test_notice_digest_imports_only_yaml() -> None:
    probe = (
        "import sys\n"
        "before = set(sys.modules)\n"
        "import scripts.ci.notice_digest\n"
        "new = {m.split('.')[0] for m in set(sys.modules) - before}\n"
        "std = set(sys.stdlib_module_names)\n"
        "extra = sorted(m for m in new if m not in std and m not in {'scripts', 'ontheloop', 'yaml', 'cython_runtime'}"
        " and not m.startswith('_cython'))\n"
        "print(extra)\n"
    )
    done = subprocess.run([sys.executable, "-c", probe], cwd=REPO, capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"


def test_telemetry_send_status_classes(monkeypatch: pytest.MonkeyPatch) -> None:
    transient.transient_statuses.cache_clear()
    assert _get_class(monkeypatch, 499) == ("http_5xx", 2)
    assert _get_class(monkeypatch, 501) == ("http_4xx", 1)


def test_transcript_ingest_holds_a_499_first_pass(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys) -> None:  # noqa: ANN001
    transient.transient_statuses.cache_clear()
    github, _, _ = install(monkeypatch)
    github.add_run(851, hours_ago=6)
    github.add_artifact(851, results_zip({"code_reviewer": "skipped no_events"}))
    github.fail["/runs/851/artifacts"] = 499
    monkeypatch.setattr(ts.time, "sleep", lambda s: None)
    code, first = ingest(tmp_path, capsys)
    assert "account run=851 attempt=1 outcome=held" in first and code == 0
    assert "851" not in load(tmp_path)["runs"]
    code, second = ingest(tmp_path, capsys)
    assert "account run=851 attempt=1 outcome=unreadable" in second and code == 1
