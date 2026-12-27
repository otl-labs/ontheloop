from __future__ import annotations

from pathlib import Path

from scripts.checks._source_roots import SourceRoot
from scripts.personas import keyed_reads, reference_hits


def test_reads_caps_and_flags_the_drop() -> None:
    many = [{"tree": "head", "op": "list", "path": str(i), "result": "ok"} for i in range(keyed_reads.MAX_READS + 5)]
    found, dropped = keyed_reads.reads({"turns": [{"reads": many}]}) or ([], False)
    assert len(found) == keyed_reads.MAX_READS and dropped is True
    assert keyed_reads.reads({"turns": [{"kind": "tool"}]}) == ([], False)


def test_reads_refuses_malformed_shapes() -> None:
    for bad in (None, {"turns": "x"}, {"turns": [{"reads": "x"}]}, {"turns": [{"reads": ["x"]}]}):
        assert keyed_reads.reads(bad) is None


def test_not_examined_lists_only_unread_out_of_bundle_hits() -> None:
    hits = {"terms": [{"hits": [{"path": "src/a.py", "in_bundle": False}, {"path": "./src/b.py", "in_bundle": False}]}]}
    body = {"reference_hits": hits}
    read = [{"tree": "head", "op": "read", "path": "src/a.py", "result": "ok"}]
    assert keyed_reads.not_examined(body, read) == ["src/b.py"]
    assert keyed_reads.not_examined({}, read) is None
    assert keyed_reads.clean_path("./a//b/") == "a/b"


def test_not_examined_reads_the_list_as_the_shell_writes_it(tmp_path: Path) -> None:
    text = {
        "src/mod.py": "def changed_function():\n    return 1\n",
        "src/opened.py": "changed_function()\n",
        "src/in_bundle.py": "changed_function()\n",
        "tests/z_caller.py": "changed_function()\n",
        "docs/guide.md": "changed_function\n",
        "docs/names_the_file.md": "changed_function\nsrc/mod.py\n",
    }
    for rel, body in text.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(body, encoding="utf-8")
    files = [{"filename": "src/mod.py", "status": "added"}]
    bundle = "=== src/mod.py ===\n\n=== src/in_bundle.py ===\n"
    hits = reference_hits.reference_hits(tmp_path, files, {}, bundle, (SourceRoot("src"),))
    read = [{"tree": "head", "op": "read", "path": "src/opened.py", "result": "ok"}]
    assert isinstance(hits, str)
    assert keyed_reads.not_examined({"reference_hits": hits}, read) == [
        "docs/names_the_file.md",
        "tests/z_caller.py",
        "docs/guide.md",
    ]
    for unreadable in ("not json", "[" * 100_000, "[]"):
        assert keyed_reads.not_examined({"reference_hits": unreadable}, read) is None
