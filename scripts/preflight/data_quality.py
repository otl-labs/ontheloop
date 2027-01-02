"""Data-quality coverage and the last run in this repository's preflight report (rec-8088), for _repository_sections.py."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from scripts import paths
from scripts.preflight.context_docs import _one_line

# Verdicts that earn an attributed stderr line, drawn from the SIX run verdicts
# scripts/data_quality_execute.py's run_checks can write to dq-latest.json: its aggregate
# expression yields HARD_GATE, FAIL, DEGRADED or PASS, its two early returns yield SKIP and its
# empty-results branch yields ERROR. PASS and SKIP are excluded because neither names a
# degradation -- they are exactly the verdicts data_quality_runner's main exits ZERO for, minus
# DEGRADED, which exits zero while naming an unavailable backend and so still owes a line.
# UNAVAILABLE and WARN are per-CHECK verdicts and unreachable at that key, so neither belongs here.
# SKIP is deliberately stdout-only here while the orient gauge scores it WATCH: the two surfaces
# disagree on purpose -- a skipped run is worth a glance in /orient, not a session-open alarm.
# An unreadable artifact deliberately gets NO verdict literal of its own: no consumer row maps an
# invented seventh value, so it degrades to a null verdict plus a read_error the renderer speaks
# and the orient gauge already scores as absent.
_DQ_ALARMING_VERDICTS = frozenset({"FAIL", "DEGRADED", "ERROR", "HARD_GATE"})


def _unreadable_dq_run(why: str) -> dict[str, Any]:
    """The named degraded last_run: a NULL verdict plus a read_error naming what could not be read.

    Deliberately not a new verdict LITERAL. .claude/skills/orient/SKILL.md scores
    data_quality.last_run.verdict against the runner's six run verdicts and reads a null or absent
    verdict as GAP, so an invented seventh literal would leave that gauge with no defined state,
    while a null verdict plus a named read_error is both mapped and strictly more informative.
    Built per call rather than copied from a module constant, because each carries its own reason.
    """
    return {
        "verdict": None,
        "read_error": _one_line(why),
        "passed": 0,
        "failed": 0,
        "warned": 0,
        "errored": 0,
        "unavailable": 0,
        "timestamp": "",
    }


def _read_last_dq_run(last_run_file: Path) -> dict | None:
    """Read logs/debug/dq-latest.json, or None when it is absent.

    A malformed payload degrades to a NULL verdict plus a read_error naming the path and the
    reason, rather than vanishing, so a broken local artifact is a named degraded state a consumer
    can see instead of an absent last_run indistinguishable from "never ran".

    Keeps the module's broad except deliberately: this path can raise IsADirectoryError or
    PermissionError (both OSError, neither ValueError) as well as JSONDecodeError, and
    a raise here would cost the report its whole data_quality key, so a narrowed catch would hide
    the coverage counts too. The exists() probe sits INSIDE that guard rather than beside it:
    Path.exists re-raises any OSError whose errno is outside (ENOENT, ENOTDIR, EBADF, ELOOP), so
    an unstattable path -- ENAMETOOLONG, or EACCES on a parent directory under a non-root runner --
    reaches it, and an unguarded probe would raise.

    The verdict is COERCED to str here -- at the one boundary, never at the membership site --
    because a well-formed JSON mapping whose verdict is a list or a mapping would otherwise reach
    the _DQ_ALARMING_VERDICTS frozenset test as an unhashable value.
    """
    try:
        if not last_run_file.exists():
            return None
        data = json.loads(last_run_file.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(data, dict):
            return _unreadable_dq_run(f"{last_run_file} does not carry a JSON object")
        # A readable object with NO verdict key is a degraded state, not the literal "unknown":
        # that literal is neither one of the runner's six run verdicts nor null, so no consumer
        # gauge maps it; the null verdict plus a read_error IS mapped (GAP), and the counts survive.
        # A missing key, a JSON null and an empty string are one condition -- no run verdict -- so
        # they take one route: a null verdict plus a read_error the gauge maps as GAP.
        missing = data.get("verdict") in (None, "")
        return {
            "verdict": None if missing else str(data["verdict"]),
            "read_error": _one_line(f"{last_run_file} carries no verdict key") if missing else None,
            "passed": data.get("passed", 0),
            "failed": data.get("failed", 0),
            "warned": data.get("warned", 0),
            "errored": data.get("errored", 0),
            "unavailable": data.get("unavailable", 0),
            "timestamp": data.get("timestamp", ""),
        }
    except Exception as exc:  # noqa: BLE001
        return _unreadable_dq_run(f"{last_run_file} could not be read ({exc})")


def check_data_quality_coverage() -> dict:
    """Report data quality check coverage from config/agent/data_quality/ YAML files.

    This does NOT execute the checks against the warehouse (that is slow and requires AWS).
    It reports: how many checks are defined, which tables are covered, and
    whether a recent run result exists in logs/debug/dq-latest.json.

    PRINT-FREE by design: print_data_quality_health renders what this records.

    Returns a dict with:
        tables_covered: int | None (None == UNKNOWN, never a hard zero)
        checks_defined: int | None (None == UNKNOWN, never a hard zero)
        coverage_error: str | None (names the path, the directory or the loader that could not be
            read -- a present-but-unreadable directory is an UNKNOWN, never a zero)
        load_errors: list[str] (one collapsed line per check file that would not parse)
        last_run: dict | None (verdict, passed, failed, timestamp from last run)
    """
    dq_dir = paths.role("data_quality")
    last_run_file = paths.current().project_root / "logs" / "debug" / "dq-latest.json"
    last_run = _read_last_dq_run(last_run_file)

    def _unknown(reason: str) -> dict:
        return {
            "tables_covered": None,
            "checks_defined": None,
            "coverage_error": reason,
            "load_errors": [],
            "last_run": last_run,
        }

    # os.scandir, guarded BY NAME, rather than Path.glob: CPython's glob swallows the OSError its
    # selector raises, so a present-but-unreadable directory returned a silent hard zero -- the
    # same "zero means unknown" shape this function exists to remove, in a smaller domain. The
    # is_dir probe sits INSIDE that same guard rather than beside it: Path.is_dir re-raises any
    # OSError whose errno is outside (ENOENT, ENOTDIR, EBADF, ELOOP), so an unstattable ROOT
    # reaches it and an unguarded probe would raise.
    try:
        if not dq_dir.is_dir():
            return _unknown(f"dq config dir missing: {dq_dir}")
        with os.scandir(dq_dir) as scan:
            check_files = sorted(Path(entry.path) for entry in scan if entry.name.endswith(".yaml"))
    except OSError as exc:
        return _unknown(f"dq config dir unreadable: {dq_dir} ({_one_line(exc)})")

    try:
        from scripts.data_quality_runner import load_checks  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return _unknown(f"dq check loader unavailable: {_one_line(exc)}")

    tables: set[str] = set()
    checks_defined = 0
    load_errors: list[str] = []
    for yf in check_files:
        # The per-file guard covers the CONSUMPTION of load_checks' return as well as the call:
        # draining the table generator is where a check object without a .table raises, and a
        # loader defect is a PARTIAL corpus (one load_errors line) rather than a raise.
        try:
            checks, _ = load_checks(yf)
            covered = {c.table for c in checks if c.table} if checks else set()
            count = len(checks) if checks else 0
        except Exception as exc:  # noqa: BLE001
            load_errors.append(f"{yf.name}: {_one_line(exc)}")
            continue
        if checks:
            tables.update(covered)
            checks_defined += count

    return {
        "tables_covered": len(tables),
        "checks_defined": checks_defined,
        "coverage_error": None,
        "load_errors": load_errors,
        "last_run": last_run,
    }


def print_data_quality_health(dq: dict | None = None) -> None:
    """Print a compact data-quality coverage summary for the ops tables: of *dq*, or of a fresh read.

    A zero count from a directory that EXISTS earns its own WARN, and an unreadable last-run
    artifact prints a null-verdict UNKNOWN line naming its read_error rather than a verdict literal
    no consumer gauge maps.

    The section and the last-run verdict ALWAYS print. The former `checks_defined <= 0` early
    return suppressed the whole block -- including a live FAIL verdict -- whenever coverage was
    unavailable, which was the exact production configuration for as long as the coverage glob
    pointed at a directory that never existed.
    """
    dq = check_data_quality_coverage() if dq is None else dq
    checks_defined = dq.get("checks_defined")
    coverage_error = dq.get("coverage_error")
    if checks_defined is None:
        print(f"\n  Data quality: coverage UNKNOWN -- {coverage_error}")
        print(
            f"[WARN] data-quality coverage is UNKNOWN, not zero -- {coverage_error} "
            "(run: bin/venv-python -m scripts.data_quality_runner)",
            file=sys.stderr,
        )
    else:
        print(f"\n  Data quality: {checks_defined} checks across {dq.get('tables_covered')} tables")
        if not checks_defined:
            print(
                "[WARN] data-quality coverage is ZERO from a directory that EXISTS and was readable -- "
                "the corpus defines no checks at all, which is an empty corpus rather than a healthy zero "
                "(run: ls config/agent/data_quality)",
                file=sys.stderr,
            )
    for load_error in dq.get("load_errors") or []:
        print(
            f"[WARN] data-quality coverage is PARTIAL -- a check file did not load ({load_error}); "
            "the counts above understate the corpus",
            file=sys.stderr,
        )

    last_run = dq.get("last_run")
    if last_run:
        read_error = last_run.get("read_error")
        if read_error:
            print(f"  Last run: verdict UNKNOWN -- the run artifact could not be read ({read_error})")
            print(
                "[WARN] data-quality last run is UNKNOWN, not clean -- the run artifact could not be read "
                f"({read_error}) (run: bin/venv-python -m scripts.data_quality_runner)",
                file=sys.stderr,
            )
            print()
            return
        # NOT re-coerced here: _read_last_dq_run already str()-coerced this value at the one
        # boundary, and a second coercion at the membership site would make the boundary's
        # coercion untested -- the shape matrix must be able to kill its removal.
        verdict = last_run.get("verdict", "unknown")
        unavailable = last_run.get("unavailable", 0)
        unavail_str = f"/{unavailable}U" if unavailable else ""
        verdict_tag = " [DEGRADED -- backend unavailable]" if verdict == "DEGRADED" else ""
        print(
            f"  Last run: {verdict}{verdict_tag} "
            f"({last_run.get('passed', 0)}P/{last_run.get('failed', 0)}F/{last_run.get('warned', 0)}W{unavail_str}) "
            f"at {last_run.get('timestamp', '')}"
        )
        if verdict in _DQ_ALARMING_VERDICTS:
            print(
                f"[WARN] data-quality last run verdict={verdict} "
                f"(errored={last_run.get('errored', 0)}, failed={last_run.get('failed', 0)}) "
                "(run: bin/venv-python -m scripts.data_quality_runner)",
                file=sys.stderr,
            )
    else:
        print("  Last run: never (run: python -m scripts.data_quality_runner)")
    print()
