"""The plan_critic scope_files index preamble (rec-6256)."""

from __future__ import annotations

import re
from pathlib import Path

from scripts.personas import plan_index, reference_hits
from scripts.personas.plan_index import ScopeEntry

ROW = re.compile(r"^(.+?) \| blob lines (\d+)-(\d+) \|")


def _entry(rel: str, text: str | None) -> ScopeEntry:
    return ScopeEntry(rel, f"=== {rel} ===\n{text if text is not None else '(absent at main)'}", text)


def _clean(token: str) -> str | None:
    return token if not token.startswith("/") and ".." not in token else None


def _build(entries: list[ScopeEntry], plan_text: str = "", base: Path | None = None) -> tuple[str, str]:
    preamble = plan_index.build(entries, plan_text, base or Path("."), _clean, lambda rel: True)
    return preamble, preamble + "\n".join(e.block for e in entries)


def _long_py(prefix: str, count: int) -> str:
    return "".join(f"def {prefix}{i}():\n    return {i}\n\n" for i in range(count))


def test_ranges_land_on_headers() -> None:
    entries = [
        _entry("a.py", "x = 1\r\ny = 2\x0cz = 3\n"),
        _entry("b/gone.py", None),
        _entry("c.md", "# T\n" + "line\n" * 500),
        _entry("d.py", _long_py("f", 150)),
    ]
    preamble, blob = _build(entries)
    lines = blob.split("\n")
    rows = [ROW.match(line) for line in preamble.splitlines()]
    found = [m for m in rows if m]
    assert [m[1] for m in found] == ["a.py", "b/gone.py", "c.md", "d.py"]
    for m in found:
        assert lines[int(m[2]) - 1] == f"=== {m[1]} ==="
    assert "| no content at main" in preamble and "(absent at main)" not in preamble.split("# end of index")[0]
    outline = [x for x in preamble.splitlines() if x.startswith("d.py: ")][0]
    first = re.search(r"f0 (\d+)-(\d+)", outline)
    assert first is not None and lines[int(first[1]) - 1] == "def f0():"


def test_forced_drop_keeps_ranges_exact(monkeypatch) -> None:
    monkeypatch.setattr(plan_index, "MAX_TIER_BYTES", 300)
    entries = [_entry(f"m{i}.py", _long_py("g", 150)) for i in range(5)]
    preamble, blob = _build(entries)
    assert "more not listed" in preamble
    lines = blob.split("\n")
    for m in filter(None, (ROW.match(line) for line in preamble.splitlines())):
        assert lines[int(m[2]) - 1] == f"=== {m[1]} ==="


def test_tier_one_is_never_cut(monkeypatch) -> None:
    entries = [_entry(f"pkg/module_{i:03d}.py", "x = 1\n") for i in range(150)]
    preamble, blob = _build(entries)
    assert len([m for m in (ROW.match(x) for x in preamble.splitlines()) if m]) == 150
    assert preamble.endswith("# end of index\n") and blob.startswith(preamble)


def test_named_paths_clean_only_scope_excluded_and_absent_marked(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.md").write_text("one\ntwo\n", encoding="utf-8")
    (tmp_path / "scope.py").write_text("a\n", encoding="utf-8")
    plan_text = "see docs/x.md and docs/missing.yaml::node:12, scope.py, /abs/p.py, ../up/q.py, 1.5/2.0 and p95/p99."
    preamble, _ = _build([_entry("scope.py", "a\n")], plan_text, tmp_path)
    named = preamble.split("# named outside scope")[1].split("\n", 1)[1].split("# end")[0]
    assert "docs/x.md | 3 lines" in named and "docs/missing.yaml | missing at main" in named
    assert "scope.py" not in named and "abs/p.py" not in named and "up/q.py" not in named
    assert "2.0" not in named and "p99" not in named


def test_unreadable_named_paths_are_marked(tmp_path: Path) -> None:
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "bin.txt").write_bytes(b"\xff\xfe")
    (tmp_path / "dir" / "big.txt").write_bytes(b"x" * (reference_hits.MAX_FILE_BYTES + 1))
    (tmp_path / "dir" / "broken.py").write_text("def (:\n" * 500, encoding="utf-8")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "link.py").symlink_to(tmp_path / "dir" / "bin.txt")
    text = plan_index.build([], "dir/bin.txt pkg/link.py dir/big.txt dir/broken.py", tmp_path, _clean, lambda r: True)
    assert "dir/bin.txt | unreadable at main" in text
    assert "pkg/link.py | unreadable at main" in text
    assert "dir/big.txt | too large at main" in text
    assert "dir/broken.py | 501 lines" in text and "dir/broken.py: (no outline)" in text


def test_named_paths_are_bounded_and_counted(tmp_path: Path) -> None:
    text = " ".join(f"d/f{i:03d}.txt" for i in range(70))
    out = plan_index.build([], text, tmp_path, _clean, lambda r: True)
    assert out.count("| missing at main") == plan_index.MAX_NAMED_PATHS and "10 more not listed" in out


def test_outline_threshold_and_no_bundle_header(tmp_path: Path) -> None:
    short = _entry("s.py", _long_py("h", 100)[: 399 * 20].rsplit("\n", 1)[0] + "\n")
    assert len(short.text.split("\n")) <= plan_index.OUTLINE_MIN_LINES
    preamble, _ = _build([short, _entry("l.py", _long_py("k", 150))])
    assert "s.py:" not in preamble.split("# outline")[-1] and "l.py: k0 " in preamble
    assert not reference_hits.BUNDLE_HEADER.search(preamble)
    assert preamble == _build([short, _entry("l.py", _long_py("k", 150))])[0]


def test_yaml_and_markdown_outlines() -> None:
    yaml_text = "".join(f"key{i}:\n  v: 1\n" * 1 for i in range(250))
    md_text = "".join(f"## H{i}\ntext\n" for i in range(250))
    preamble, blob = _build([_entry("y.yaml", yaml_text), _entry("m.md", md_text)])
    assert "key0 " in preamble and "H0 " in preamble.replace("## ", "")
    lines = blob.split("\n")
    first = re.search(r"key0 (\d+)-(\d+)", preamble)
    assert first is not None and lines[int(first[1]) - 1] == "key0:"
