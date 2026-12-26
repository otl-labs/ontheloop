"""Decisions-JSONL direct-write-path enforcement (Decision 104)."""

from __future__ import annotations

import re

from scripts.checks import _common, registry
from scripts.checks._source_roots import source_dirs


@registry.register("validate_decisions_local_writes", owner="platform")
def validate_decisions_local_writes(failed: list[str]) -> None:
    """Enforce that no .py file directly writes to .decisions-index.jsonl.

    The local decisions cache is a read-only downstream projection of the DuckLake reader.
    All writes must go through scripts.ops_data_portal (file_decision, update_decision)
    which handles write-through. Cache rebuild happens via sync_ops pull only.

    Whitelisted files (permitted to write directly):
      - scripts/ops_data_portal.py  (write-through cache update)
      - scripts/sync/ops.py         (cache rebuild from the DuckLake reader)

    Declares examined(non-whitelisted .py files read and pattern-scanned, unit="py files") (Decision 170);
    an unreadable file is not scanned and not counted.
    """
    print("\n=== Decisions JSONL write-path enforcement ===")
    scripts_dir = _common.ROOT / "scripts"
    personal_dir = _common.ROOT / "personal_scripts"
    _WHITELIST = {
        scripts_dir / "ops_data_portal.py",
        scripts_dir / "sync" / "ops.py",
    }
    accessor = r"""(?:\w+\.)*(?:decisions_jsonl\(\)|cache_path\(\s*["']ops_decisions["']\s*\))"""
    mode = r"""["'][rbt]*[awx+][rwxabt+]*["']"""
    helpers = r"(?:_append_to_local_jsonl|_write_rows_to_local|upsert_cache_row)"
    # One character or bracketed group of call arguments, so a wrapped helper call stays inside its own brackets.
    argument = r"(?:[^()]|\((?:[^()]|\([^()]*\))*\))"
    writes = [
        rf"{{path}}\.(?:open\([^)]*{mode}|write_text\(|write_bytes\()",
        rf"\bopen\(\s*{{path}}\s*,[^)]*{mode}",
        rf"{helpers}\({argument}*?{{path}}",
    ]
    alias = rf"\b(?P<alias>\w+)\s*(?::[^=\n]+)?=\s*{accessor}.*?"
    _PATTERNS = [
        re.compile(r'\.decisions-index\.jsonl.*open\(.*["\'][aw]["\']', re.DOTALL),
        re.compile(r'DECISIONS_JSONL\.open\(["\'][aw]["\']'),
        re.compile(r'decisions.index\.jsonl.*["\'][aw]["\']'),
        *(re.compile(w.replace("{path}", accessor)) for w in writes),
        *(re.compile(alias + w.replace("{path}", r"\b(?P=alias)\b"), re.DOTALL) for w in writes),
    ]
    errors: list[str] = []
    scanned = 0

    search_dirs = [_common.ROOT / d for d in source_dirs(_common.ROOT, skip=("src",))]
    if personal_dir.exists():
        search_dirs.append(personal_dir)

    for search_dir in search_dirs:
        for py_file in sorted(search_dir.glob("**/*.py")):
            if py_file in _WHITELIST:
                continue
            try:
                content = py_file.read_text(encoding="utf-8")
            except OSError:
                continue
            scanned += 1
            for pattern in _PATTERNS:
                if pattern.search(content):
                    rel = py_file.relative_to(_common.ROOT)
                    errors.append(
                        f"{rel}: writes to .decisions-index.jsonl but not on decisions write-path whitelist. "
                        f"See validate_decisions_local_writes docstring."
                    )
                    break

    registry.examined(scanned, unit="py files")
    if errors:
        print("Decisions JSONL write-path violations:")
        for e in errors:
            print(f"  - {e}")
        for e in errors:
            failed.append(e)
    else:
        print("All .decisions-index.jsonl writes originate from whitelisted files.")
