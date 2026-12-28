"""Write a source registry under a fixture root: an empty shipped part and every entry in the instance part (rec-6311)."""

from __future__ import annotations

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
