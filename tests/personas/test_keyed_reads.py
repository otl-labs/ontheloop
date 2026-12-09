from __future__ import annotations

from scripts.personas import keyed_reads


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
