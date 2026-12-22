"""Mirror tests for search.py: the whole payload is masked before the match; hits, caps, snippets and the scan budget."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from src.common import ducklake_event_content as content
from src.lambdas.ducklake_telemetry_content_reader import masked, search
from src.sensitive_values import mask

pytestmark = pytest.mark.unit

_SID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
_TOKEN = "ghp_" + "c" * 40


def _row(text: str, event_id: str = "E1", purpose: str = "response", index: int = 0, total: int = 9) -> dict[str, Any]:
    return {
        "session_id": _SID,
        "producer": "claude_code",
        "event_id": event_id,
        "parser_version": 3,
        "purpose": purpose,
        "content": text,
        "content_uri": None,
        "content_sha256": "0" * 64,
        "content_bytes": len(text.encode("utf-8")),
        "content_omitted_reason": None,
        "step": index + 1,
        "total_rows": total,
        "conflicted_grain_keys": [],
    }


def _serve(rows: list[dict[str, Any]], pattern: str, remaining: Any = None, **over: Any) -> dict[str, Any]:
    values = {"pattern": pattern, "case_insensitive": False, "max_hits": 20, "snippet_bytes": 200, "from_row": 0, **over}
    (envelope,), _ = search.serve_search(rows, values, remaining)
    return envelope


def test_mask_runs_before_the_match() -> None:
    row = _row(f"before {_TOKEN} after")
    assert _serve([row], _TOKEN[:12])["counts"]["total"] == 0 and _serve([row], "c" * 8)["counts"]["total"] == 0
    envelope = _serve([row], "before ")
    (hit,) = envelope["hits"]
    assert _TOKEN not in str(envelope) and "[REDACTED:GITHUB_TOKEN]" in hit["snippet"]
    assert envelope["mask_counts"] == {"GITHUB_TOKEN": 1}


def test_snippet_never_splits_a_redaction_marker_or_utf8() -> None:
    failures = []
    for width in range(24):
        text = "\u65e5" * width + _TOKEN + "\u65e5" * 3 + " needle " + "\u00e9" * width + _TOKEN + "z" * width
        whole = mask(text, masked.PROFILE).text.encode("utf-8")
        for cap in range(0, 80, 3):
            (hit,) = _serve([_row(text)], "needle", snippet_bytes=cap)["hits"]
            snippet = hit["snippet"]
            rest = snippet.replace("[REDACTED:GITHUB_TOKEN]", "")
            if "[" in rest or "]" in rest or "REDACTED" in rest or "\ufffd" in snippet or snippet.encode() not in whole:
                failures.append((width, cap))
    assert not failures
    (hit,) = _serve([_row(f"a {_TOKEN} b")], "REDACTED", snippet_bytes=8)["hits"]
    assert "[REDACTED:GITHUB_TOKEN]" in hit["snippet"]


def test_ascii_fold_keeps_offsets_exact() -> None:
    text = "\u0130\u65e5 Needle NEEDLE \u00c9t\u00e9"
    payload = text.encode("utf-8")
    assert _serve([_row(text)], "needle")["counts"]["total"] == 0
    hits = _serve([_row(text)], "needle", case_insensitive=True)["hits"]
    assert [payload[h["offset"] : h["offset"] + 6] for h in hits] == [b"Needle", b"NEEDLE"]
    assert _serve([_row(text)], "\u00e9t\u00e9", case_insensitive=True)["counts"]["total"] == 0


def test_hits_cap_per_row_and_max_hits_at_row_boundaries() -> None:
    rows = [_row("abc " * 5, f"E{i}", index=i) for i in range(4)]
    envelope = _serve(rows, "abc", max_hits=7)
    assert [h["event_id"] for h in envelope["hits"]] == ["E0"] * 3 + ["E1"] * 3
    assert {h["row_matches"] for h in envelope["hits"]} == {5}
    assert envelope["counts"] == {"total": 20, "per_purpose": {"response": 20}, "rows_matched": 4}
    assert (envelope["truncated"], envelope["next_from_row"], envelope["complete"]) == (True, 2, True)
    one = _serve(rows[:1], "abc", max_hits=2)
    assert len(one["hits"]) == 2 and one["truncated"] is True and one["next_from_row"] is None
    later = _serve(rows, "abc", max_hits=3, from_row=5)
    assert later["next_from_row"] == 6
    whole = _serve(rows[:2], "abc")
    assert (len(whole["hits"]), whole["truncated"], whole["next_from_row"]) == (6, False, None)


def test_budget_stop_and_oversized_blob_rows_are_listed_unscanned(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_a: Any, **_k: Any) -> bytes:
        raise AssertionError("an oversized blob is never fetched")

    monkeypatch.setattr(content.BLOB_STORE, "get_blob", never, raising=False)
    big = {**_row("", "BIG"), "content": None, "content_uri": "s3://b/k", "content_bytes": search.MAX_ROW_BYTES + 1}
    gone = {**_row("", "GONE"), "content": None, "content_omitted_reason": "too_large", "content_bytes": 7}
    envelope = _serve([big, gone, _row("needle")], "needle")
    assert [(u["event_id"], u["reason"]) for u in envelope["unscanned"]] == [("BIG", "too_large"), ("GONE", "omitted")]
    assert (envelope["complete"], envelope["rows_scanned"], envelope["counts"]["total"]) == (False, 1, 1)
    assert _serve([gone, _row("needle")], "needle")["complete"] is True
    rows = [_row("needle", f"E{i}", index=i) for i in range(3)]
    slow = _serve(rows, "needle", remaining=lambda: 1.0, from_row=4)
    assert (slow["rows_scanned"], slow["complete"], slow["truncated"], slow["next_from_row"]) == (1, False, True, 5)
    assert [(u["event_id"], u["reason"]) for u in slow["unscanned"]] == [("E1", "time_budget"), ("E2", "time_budget")]
    empty = _serve([{**_row(""), "event_id": None, "total_rows": 3}], "needle", from_row=9)
    assert (empty["hits"], empty["total_rows"], empty["complete"]) == ([], 3, True)


def test_counts_only_mode_serves_no_snippet() -> None:
    rows = [_row("needle " * 4, "E1"), _row("needle", "E2", "thinking", 1)]
    values = {"pattern": "needle", "case_insensitive": False, "max_hits": 0, "snippet_bytes": 200, "from_row": 0}
    (envelope,), served = search.serve_search(rows, values, None)
    assert envelope["hits"] == [] and served == masked.Served(0, 0, {})
    assert envelope["counts"] == {"total": 5, "per_purpose": {"response": 4, "thinking": 1}, "rows_matched": 2}
    assert (envelope["complete"], envelope["truncated"], envelope["next_from_row"]) == (True, False, None)


def test_hit_carries_row_hashes_and_envelope_sums_mask_counts() -> None:
    rows = [_row(f"needle {_TOKEN}", "E1"), _row(f"{_TOKEN} needle", "E2", index=1)]
    values = {"pattern": "needle", "case_insensitive": False, "max_hits": 20, "snippet_bytes": 200, "from_row": 0}
    (envelope,), served = search.serve_search(rows, values, None)
    for hit, row in zip(envelope["hits"], rows):
        payload = mask(row["content"], masked.PROFILE).text.encode("utf-8")
        assert hit["masked_sha256"] == hashlib.sha256(payload).hexdigest() and hit["content_sha256"] == "0" * 64
        assert payload[hit["offset"] : hit["offset"] + 6] == b"needle"
    assert envelope["mask_counts"] == {"GITHUB_TOKEN": 2} and envelope["data_class"] == "untrusted_transcript"
    assert envelope["detector"].startswith("read_masked@")
    assert served.rows == 2 and served.mask_counts == {"GITHUB_TOKEN": 2}
    assert served.masked_bytes == sum(len(h["snippet"].encode()) for h in envelope["hits"])


def test_conflicted_grain_keys_are_reported_and_mark_incomplete() -> None:
    conflict = {"table_name": "telemetry_transcripts", "producer": "claude_code", "event_id": "E1", "parser_version": 3}
    envelope = _serve([{**_row("needle"), "conflicted_grain_keys": [conflict]}], "needle")
    assert envelope["conflicts"] == [conflict] and envelope["complete"] is False
    assert envelope["counts"]["total"] == 1 and len(envelope["hits"]) == 1
