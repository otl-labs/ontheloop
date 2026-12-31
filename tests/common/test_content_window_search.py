"""transcript_window_search_masked over a real DuckDB golden catalog (full tier): equal to masking everything (rec-6276)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

from src.common import ducklake_content_read_verbs as cv  # noqa: E402
from src.common import ducklake_event_reads as ev  # noqa: E402
from src.common import ducklake_runtime as rt  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import masked, window_search  # noqa: E402
from src.sensitive_values import mask  # noqa: E402
from src.telemetry.identity import _assemble_ulid  # noqa: E402
from tests.fixtures import duckdb_connect  # noqa: E402
from tests.fixtures import telemetry_read_db as db  # noqa: E402

pytestmark = pytest.mark.unit

_ENTRY = cv.CONTENT_READS["transcript_window_search_masked"]
_TOKEN = "ghp_" + "v" * 40
_REAL, _FAKE = "01BRZ3NDEKTSV4RRFFQ69G5FBW", "01BRZ3NDEKTSV4RRFFQ69G5FBX"
_FIRST = datetime(2026, 12, 18, tzinfo=timezone.utc)
_NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)
_TEXTS = (
    "quokka in a plain response",
    "Quokka with a capital and \u00c9t\u00e9",
    f"quokka token {_TOKEN} end",
    "account 1234" + "5678" + "9012 quokka",
    "nothing to see",
    "a fourth quokka row",
    f"only the secret {_TOKEN}",
)


def _sid(day: int, n: int) -> str:
    ms = int((_FIRST + timedelta(days=day, hours=1)).timestamp() * 1000)
    return _assemble_ulid(ms, n.to_bytes(10, "big"))


def _row(day: int, n: int, at: int, text: str | None, project: str = _REAL, **over: Any) -> dict[str, Any]:
    started = _FIRST + timedelta(days=day, hours=1)
    return db.base_row(
        **{
            "project_id": project,
            "session_id": _sid(day, n),
            "session_started_at": started,
            "event_id": f"{day}{n}{at}".rjust(26, "0"),
            "event_timestamp": started + timedelta(seconds=at),
            "source_ordinal": at,
            "purpose": "response",
            "origin": "agent",
            "content": text,
            "content_bytes": None if text is None else len(text.encode("utf-8")),
            "content_sha256": f"{day}{n}{at}{len(text or '')}".rjust(64, "0"),
            **over,
        }
    )


def _rows() -> list[dict[str, Any]]:
    rows = [_row(day, 1, at, text) for day in range(3) for at, text in enumerate(_TEXTS)]
    rows += [_row(day, 2, at, _TEXTS[at % 2]) for day in range(3) for at in range(5)]
    return rows


def _catalog(rows: list[dict[str, Any]]) -> Any:
    con = db.open_memory_catalog()
    db.insert_projects(con, [{"project_id": _REAL, "purpose": "real"}, {"project_id": _FAKE, "purpose": "synthetic"}])
    db.insert_rows(con, "telemetry_transcripts", rows)
    return con


def _search(con: Any, pattern: str, **over: Any) -> dict[str, Any]:
    params = {"day_from": "2026-12-18", "day_to": "2026-12-20", "pattern": pattern, **over}
    values = cv.window_search_values(ev.bind_values(_ENTRY, params), params, _NOW)
    (envelope,), _ = window_search.serve_window_search(
        lambda day: window_search.run_day(con, day, values), values, lambda: 0.0
    )
    return envelope


def _reference(rows: list[dict[str, Any]], pattern: str, fold: bool) -> dict[str, tuple[list[tuple[str, int]], int]]:
    """Mask every row, then match: session -> (the first three matching rows with offsets, further matching rows)."""
    needle = pattern.encode("utf-8").lower() if fold else pattern.encode("utf-8")
    found: dict[str, list[tuple[str, int]]] = {}
    for row in sorted(rows, key=lambda r: (r["event_timestamp"], r["source_ordinal"], r["event_id"])):
        payload = mask(row["content"], masked.PROFILE).text.encode("utf-8")
        at = (payload.lower() if fold else payload).find(needle)
        if at >= 0:
            found.setdefault(row["session_id"], []).append((row["event_id"], at))
    return {sid: (hits[:3], len(hits) - len(hits[:3])) for sid, hits in found.items()}


def _answer(envelope: dict[str, Any]) -> dict[str, tuple[list[tuple[str, int]], int]]:
    return {s["session_id"]: ([(x["event_id"], x["offset"]) for x in s["hits"]], s["more"]) for s in envelope["sessions"]}


def test_window_search_equals_mask_everything_then_match() -> None:
    rows = _rows()
    con = _catalog(rows)
    cases = [
        ("quokka", False),
        ("quokka", True),
        ("QUOKKA WITH", True),
        ("\u00c9t\u00e9", False),
        (_TOKEN[:16], False),
        ("v" * 12, True),
        ("token [REDACTED:GITHUB_TOKEN] end", False),
        ("[REDACTED:ACCOUNT_ID] quokka", False),
        ("absent-phrase", False),
    ]
    for pattern, fold in cases:
        envelope = _search(con, pattern, case_insensitive=fold)
        expected = _reference(rows, pattern, fold)
        assert _answer(envelope) == expected, (pattern, fold)
        assert envelope["sessions_matched"] == len(expected) and envelope["complete"] is True
        assert _TOKEN not in str(envelope)
    assert _reference(rows, "quokka", False) and not _reference(rows, _TOKEN[:16], False)
    assert [s["session_id"] for s in _search(con, "quokka")["sessions"]] == [_sid(d, n) for d in (2, 1, 0) for n in (2, 1)]
    narrowed = _search(con, "quokka", producers=["litellm"], purposes=["response"])
    assert narrowed["sessions"] == [] and _search(con, "quokka", purposes=["thinking"])["sessions"] == []


def test_superseded_row_is_never_returned() -> None:
    old = _row(0, 3, 0, "superseded-marker old", parser_version=1)
    new = _row(0, 3, 0, "replacement text", parser_version=2)
    con = _catalog([old, new])
    assert _search(con, "superseded-marker")["sessions"] == []
    (session,) = _search(con, "replacement")["sessions"]
    assert session["hits"][0]["parser_version"] == 2 and _search(con, "replacement")["conflicts"] == []


def test_conflicted_key_is_reported_and_the_answer_is_incomplete() -> None:
    con = _catalog([_row(0, 4, 0, "first version needle"), _row(0, 4, 0, "another version needle")])
    envelope = _search(con, "needle")
    assert envelope["complete"] is False
    (conflict,) = envelope["conflicts"]
    assert conflict == {"producer": "claude_code", "event_id": "040".rjust(26, "0"), "parser_version": 1}
    assert len(envelope["sessions"][0]["hits"]) == 1


def test_only_real_projects_are_searched_and_counted() -> None:
    rows = _rows()
    before = _search(_catalog(rows), "quokka")
    synthetic = [
        _row(0, 7, 0, "quokka from a drill", _FAKE),
        _row(0, 7, 1, None, _FAKE, content_uri="s3://bucket/object", content_bytes=10),
        _row(0, 7, 2, "quokka one", _FAKE),
        _row(0, 7, 2, "quokka two", _FAKE),
    ]
    assert _search(_catalog(rows + synthetic), "quokka") == before
    held = _row(0, 8, 0, None, content_uri="s3://bucket/object", content_bytes=10)
    envelope = _search(_catalog(rows + [held]), "quokka")
    assert envelope["unsearched_objects"] == 1 and envelope["complete"] is False


_BIG_ROWS, _BIG_BYTES, _BIG_SESSIONS = 40_000, 10_240, 200
# 300 strings of base64 of hash bytes: text that barely compresses, as a stored day's large rows may.
_POOL_SQL = (
    "CREATE TABLE pool AS SELECT p, (SELECT string_agg(to_base64(unhex(md5((p * 100000 + j)::VARCHAR))), '') "
    "FROM range(2700) x(j)) AS t FROM range(300) q(p)"
)


def _write_day(path: Path, rows: int = _BIG_ROWS, size: int = _BIG_BYTES, content: str | None = None) -> list[str]:
    con = duckdb_connect.connect()
    con.execute("SET TimeZone='UTC'")
    con.execute(_POOL_SQL)
    sessions = [_sid(0, n) for n in range(_BIG_SESSIONS)]
    con.execute("CREATE TABLE ids (i BIGINT, sid VARCHAR)")
    con.executemany("INSERT INTO ids VALUES (?, ?)", list(enumerate(sessions)))
    start = f"make_timestamptz({int((_FIRST + timedelta(hours=1)).timestamp())}000000)"
    values = {
        "producer": "'claude_code'",
        "parser_version": "1",
        "tenant_id": "'01ARZ3NDEKTSV4RRFFQ69G5FAV'",
        "project_id": f"'{_REAL}'",
        "event_id": "lpad(CAST(n AS VARCHAR), 26, '0')",
        "session_id": "sid",
        "session_started_at": start,
        "event_timestamp": f"{start} + to_seconds(n)",
        "created_timestamp": start,
        "source_ordinal": "n",
        "purpose": "'response'",
        "origin": "'agent'",
        "content": content or f"repeat(md5(CAST(n AS VARCHAR)), {size // 32})",
        "content_sha256": "md5(CAST(n AS VARCHAR)) || md5(CAST(n AS VARCHAR))",
        "content_bytes": str(size),
    }
    columns = ", ".join(
        f"CAST({values.get(name, 'NULL')} AS {sql_type}) AS {name}"
        for name, sql_type in db.table_columns("telemetry_transcripts").items()
    )
    con.execute(
        f"COPY (SELECT {columns} FROM range({rows}) t(n) JOIN ids ON ids.i = n % {_BIG_SESSIONS}) TO '{path}' (FORMAT PARQUET)"
    )
    con.close()
    return sessions


def _reader_con(day: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    def open_connection(**_: Any) -> Any:
        con = duckdb_connect.connect()
        con.execute("SET threads=1")
        con.execute("SET TimeZone='UTC'")
        alias = rt.TELEMETRY_CATALOG_ALIAS
        con.execute(f"ATTACH ':memory:' AS {alias}")
        con.execute(f"CREATE VIEW {alias}.telemetry_transcripts AS SELECT * FROM read_parquet('{day}')")
        for table in db.TABLES:
            if table != "telemetry_transcripts":
                columns = ", ".join(f"{name} {sql_type}" for name, sql_type in db.table_columns(table).items())
                con.execute(f"CREATE TABLE {alias}.{table} ({columns})")
        projects = rt.resolve_table_spec("ops_projects").current_table
        ddl = ", ".join(f"{name} {sql_type}" for name, sql_type in db.projects_columns())
        con.execute(f"CREATE TABLE {alias}.{projects} ({ddl})")
        db.insert_projects(con, [{"project_id": _REAL, "purpose": "real"}])
        return con

    monkeypatch.setattr(rt, "open_connection", open_connection)
    monkeypatch.setattr(rt, "fetch_dsn", lambda *a, **k: {})
    monkeypatch.setattr(ev, "TELEMETRY_TEMP_DIRECTORY", str(tmp_path / "spill"))
    return ev._telemetry_opener("m", "p", "/e", memory_limit=cv.CONTENT_MEMORY_LIMIT, settings=cv.CONTENT_READER_SETTINGS)()


def test_key_first_scan_runs_inside_the_reader_memory_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    day = tmp_path / "day.parquet"
    sessions = _write_day(day)
    con = _reader_con(day, tmp_path, monkeypatch)
    pattern = "c4ca4238a0b9"  # pragma: allowlist secret (the head of md5 of 1)
    params = {"day_from": "2026-12-18", "day_to": "2026-12-18", "pattern": pattern, "max_sessions": 200}
    values = cv.window_search_values(ev.bind_values(_ENTRY, params), params, _NOW)
    for _ in range(2):
        (envelope,), _served = window_search.serve_window_search(
            lambda d: window_search.run_day(con, d, values), values, lambda: 0.0
        )
        assert [s["session_id"] for s in envelope["sessions"]] == [sessions[1]]
    con.close()


_FLAGGED_ROWS, _FLAGGED_BYTES = 9_000, 45_000  # 405 MB of flagged text in one day


def test_window_scan_fits_the_reader_memory_limit_on_a_large_day(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every row is flagged, so none may be held for the whole day (rec-7598). Masking 405 MB takes minutes: identity."""
    day = tmp_path / "day.parquet"
    number = "1234" + "5678" + "9012"
    content = f"(SELECT substr(t, 1 + CAST(n % 997 AS INTEGER), {_FLAGGED_BYTES}) FROM pool WHERE p = n % 300) || ' {number} '"
    _write_day(day, rows=_FLAGGED_ROWS, size=_FLAGGED_BYTES, content=content)
    monkeypatch.setattr(window_search, "mask", lambda text, profile: SimpleNamespace(text=text, counts={}))
    con = _reader_con(day, tmp_path, monkeypatch)
    params = {"day_from": "2026-12-18", "day_to": "2026-12-18", "pattern": number, "max_sessions": 200}
    values = cv.window_search_values(ev.bind_values(_ENTRY, params), params, _NOW)
    (envelope,), _served = window_search.serve_window_search(
        lambda d: window_search.run_day(con, d, values), values, lambda: 0.0
    )
    assert len(envelope["sessions"]) == _BIG_SESSIONS
    assert sum(len(s["hits"]) + s["more"] for s in envelope["sessions"]) == _FLAGGED_ROWS
    con.close()
