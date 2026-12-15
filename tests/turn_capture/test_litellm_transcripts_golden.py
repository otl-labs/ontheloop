"""The litellm transcript golden (rec-6085): map_transcripts rows pinned by their own index, outside the registry."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from src.turn_capture import litellm_producer as lp
from src.turn_capture import litellm_transcripts as lt
from src.turn_capture.render import render_rows_json

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests" / "fixtures" / "turn_capture" / "golden" / "litellm_transcripts"
INDEX_REL = "tests/fixtures/turn_capture/golden/litellm_transcripts/index.json"
LOSS = ("content_log_short", "content_seq_gap", "content_unreadable_line", "content_turn_unmapped", "assistant_turn_unmapped")


def _cases(name: str) -> list[dict[str, Any]]:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))["cases"]


def _recompute(case: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    done = lt.map_transcripts(case["events"], case["host_run"].encode(), case["content"])
    assert isinstance(done, lt.Transcripts)
    return json.loads(render_rows_json(done.rows)), dict(done.diagnostics)


def _index() -> dict[str, Any]:
    return json.loads((GOLDEN / "index.json").read_text(encoding="utf-8"))


def _digest(index: dict[str, Any]) -> str:
    parts = []
    for name in index["cases"]:
        rows = [row for case in _cases(name) for row in case["expected_rows"]]
        parts.append(f"{name}\n" + json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


@pytest.mark.parametrize("name", _index()["cases"])
def test_recomputed_rows_equal_each_cases_expected_rows(name: str) -> None:
    for case in _cases(name):
        rows, diagnostics = _recompute(case)
        assert rows == case["expected_rows"] and diagnostics == case["expected_diagnostics"]


def test_tool_round_with_repair_maps_with_zero_loss_diagnostics() -> None:
    (case,) = _cases("tool_round_with_repair.json")
    _, diagnostics = _recompute(case)
    assert not any(diagnostics.get(name) for name in (*LOSS, "system_hash_mismatch"))


def test_index_digest_and_version_match() -> None:
    index = _index()
    assert index["golden_digest"] == _digest(index)
    assert index["parser_version"] == lp.PARSER_VERSION


def _base_index() -> tuple[str, dict[str, Any] | None]:
    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)

    base = git("merge-base", "HEAD", "origin/main")
    if base.returncode != 0 or not base.stdout.strip():
        return "unreadable", None
    sha = base.stdout.strip()
    if not git("ls-tree", "-r", "--name-only", sha, "--", INDEX_REL).stdout.strip():
        return ("absent", None) if git("cat-file", "-e", sha).returncode == 0 else ("unreadable", None)
    shown = git("show", f"{sha}:{INDEX_REL}")
    return ("present", json.loads(shown.stdout)) if shown.returncode == 0 else ("unreadable", None)


def test_a_changed_digest_needs_a_parser_version_change_against_main() -> None:
    state, base = _base_index()
    if state == "unreadable":
        if os.environ.get("CI"):
            pytest.fail("origin/main is unreadable in CI: the golden check cannot run (Decision 208 cl.1)")
        pytest.skip("env: origin/main unreadable locally, advisory skip (Decision 208 cl.1)")
    if base is None:
        return
    index = _index()
    if index["golden_digest"] != base["golden_digest"]:
        assert index["parser_version"] != base["parser_version"]
