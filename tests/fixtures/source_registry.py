"""Write a source registry under a fixture root: an empty shipped part and every entry in the instance part (rec-6311)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts.ops_portal.source_registry import part_paths


def write_registry(root: Path, entries: object, shipped: object = ()) -> Path:
    """Write both parts and return the instance part's path. A str is written as is, for a malformed file."""
    for path, content in zip(part_paths(root), (list(shipped) if isinstance(shipped, tuple) else shipped, entries)):
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content if isinstance(content, str) else yaml.safe_dump({"entries": content}, sort_keys=False)
        path.write_text(text, encoding="utf-8")
    return part_paths(root)[1]


def raw_probe_count(text: str) -> int:
    """Quoted entries under every acceptance_probes key, counted from the raw text (flow or block style)."""
    lines, total = text.split("\n"), 0
    for n, line in enumerate(lines):
        key = re.match(r"\s+acceptance_probes:(.*)$", line)
        if not key:
            continue
        chunks = [key.group(1)]
        for follow in lines[n + 1 :]:
            if not re.match(r"\s+- [\"']", follow):
                break
            chunks.append(follow)
        total += sum(len(re.findall(r"\"[^\"]*\"|'[^']*'", c)) for c in chunks)
    return total


def probes_checked(output: str) -> int:
    """The acceptance probe count check_source_registry prints."""
    found = re.search(r"(\d+) acceptance probe\(s\) checked", output)
    assert found, output
    return int(found.group(1))
