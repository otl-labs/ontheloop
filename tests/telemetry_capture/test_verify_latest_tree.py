"""`verify --tree latest` checks the most recently written transcript, so a stored command needs no shell expansion."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from scripts.telemetry_capture import __main__ as cli
from scripts.telemetry_capture import verify


def test_latest_resolves_to_the_newest_transcript(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    out: list[str] = []
    argv = ["verify", "--no-alarms", "--assert-class-zero", "column_mismatch", "--tree", "latest"]
    assert cli.main(argv, out=out.append) == 2
    assert out == ["verify: no transcript on this machine"]

    seen: list[tuple[Path, str]] = []

    def fake(tree: Path, session_id: str, **_kwargs: object) -> verify.VerifyResult:
        seen.append((tree, session_id))
        raise RuntimeError("stop")

    monkeypatch.setattr(verify, "run_verify", fake)
    for index, name in enumerate(("newer", "older")):
        path = tmp_path / ".claude" / "projects" / f"p{index}" / f"{name}.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text("{}\n", encoding="utf-8")
        os.utime(path, (1000 - index, 1000 - index))
    with pytest.raises(RuntimeError, match="stop"):
        cli.main(argv, out=out.append, reader_factory=object)
    assert seen == [(tmp_path / ".claude" / "projects" / "p0" / "newer.jsonl", "newer")]


def test_the_stored_command_uses_latest() -> None:
    assert verify.acceptance_for("column_mismatch").endswith(" column_mismatch --tree latest")
