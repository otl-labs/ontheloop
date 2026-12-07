from __future__ import annotations

import os
from pathlib import Path

import pytest

from scripts.personas import egress_launcher as L


def _put(tmp_path: Path, data: bytes) -> str:
    (tmp_path / "content.jsonl").write_bytes(data)
    return str(tmp_path)


def test_content_ok_and_absent(tmp_path: Path) -> None:
    assert L.read_content(_put(tmp_path, b'{"seq": 1}\n')) == ('{"seq": 1}\n', "ok")
    assert L.read_content(str(tmp_path / "missing")) == (None, "absent")


def test_oversize_content_is_null_and_verdict_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(L, "MAX_CONTENT", 5)
    assert L.read_content(_put(tmp_path, b"x" * 6)) == (None, "oversize_or_unreadable")
    (tmp_path / "events.json").write_text('{"a": 1}')
    assert L.read_events(str(tmp_path)) == {"a": 1}


def test_symlink_dangling_symlink_fifo_and_bad_utf8(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.write_text("x")
    link = tmp_path / "l"
    link.mkdir()
    os.symlink(real, link / "content.jsonl")
    assert L.read_content(str(link)) == (None, "oversize_or_unreadable")
    dangling = tmp_path / "d"
    dangling.mkdir()
    os.symlink(tmp_path / "gone", dangling / "content.jsonl")
    assert L.read_content(str(dangling)) == (None, "oversize_or_unreadable")
    fifo = tmp_path / "f"
    fifo.mkdir()
    os.mkfifo(fifo / "content.jsonl")
    assert L.read_content(str(fifo)) == (None, "oversize_or_unreadable")
    bad = tmp_path / "b"
    bad.mkdir()
    assert L.read_content(_put(bad, b"\xff\xfe")) == (None, "oversize_or_unreadable")


def test_control_bytes_pass_the_encoded_bound_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(L, "MAX_CONTENT_ENCODED", 100)
    assert L.read_content(_put(tmp_path, b"\x01" * 20)) == (None, "oversize_or_unreadable")
    assert L.read_content(_put(tmp_path, b"\x01" * 10))[1] == "ok"
    monkeypatch.undo()
    big = tmp_path / "big"
    big.mkdir()
    assert L.read_content(_put(big, b"\x01" * L.MAX_CONTENT)) == (None, "oversize_or_unreadable")


def test_events_reader_unchanged_by_the_shared_guard(tmp_path: Path) -> None:
    (tmp_path / "events.json").write_text('{"a": 1}')
    assert L.read_events(str(tmp_path)) == {"a": 1}
