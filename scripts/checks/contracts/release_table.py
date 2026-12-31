"""Loader and bucket lookup for docs/contracts/release-classification.yaml (rec-5563) and its rows file (rec-6719).

The sole read path for consumers of the release classification table. A lookup, not Decision 292 cl.5's path
resolver (rec-5564's role-to-path seam). Never raises at import; load() raises ValueError on a table that is bad or cannot
be read, and no other error.

The contract holds the rules and ROWS_REL the path tables (ROW_KEYS). A table is read from one place only: where a rows
file stands beside the contract it holds all three keys and the contract none, and a contract that holds none of them
needs the rows file. The rows file is looked for only beside a contract that stands at CONTRACT_REL, so load() refuses a
contract without rows at any other path: neither a lost file nor a copied contract reads as an empty table.

CLI: python -m scripts.checks.contracts.release_table --path P | --list KIND
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Hashable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common

CONTRACT_REL = "docs/contracts/release-classification.yaml"
ROWS_REL = "config/release/classification_rows.yaml"
ROW_KEYS = ("exact_only", "directories", "files")
REASONED = "repository_only"


@dataclass(frozen=True)
class Row:
    kind: str
    bucket: str | None = None
    parts: tuple[str, ...] = ()
    rec: str | None = None
    # compare=False: a reason never makes a row differ from the default it repeats
    reason: dict[str, Any] | None = field(default=None, compare=False)


def _loader() -> type[yaml.SafeLoader]:
    class Loader(yaml.SafeLoader):
        pass

    def construct(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _value in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if not isinstance(key, Hashable):
                raise yaml.YAMLError(f"line {key_node.start_mark.line + 1}: a key must be a plain value")
            if key in seen:
                raise yaml.YAMLError(f"duplicate key {key!r}")
            seen.add(key)
        return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)

    Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct)
    return Loader


_LOADER = _loader()


def _row(key: str, value: Any) -> Row:
    if isinstance(value, str):
        return Row("bucket", bucket=value)
    if isinstance(value, dict) and REASONED in value:
        return Row("bucket", bucket=REASONED, reason=value)
    if isinstance(value, dict) and set(value) == {"split", "rec"}:
        parts = value["split"]
        if not isinstance(parts, list) or not all(isinstance(p, str) for p in parts) or not isinstance(value["rec"], str):
            raise ValueError(f"row {key!r}: split must be a list of bucket names and rec a string")
        return Row("split", parts=tuple(parts), rec=value["rec"])
    if isinstance(value, dict) and set(value) == {"candidate", "rec"}:
        if not isinstance(value["candidate"], str) or not isinstance(value["rec"], str):
            raise ValueError(f"row {key!r}: candidate and rec must be strings")
        return Row("candidate", bucket=value["candidate"], rec=value["rec"])
    raise ValueError(f"row {key!r}: must be a bucket name, {{split, rec}}, {{candidate, rec}} or {{repository_only, why}}")


def _rows(name: str, section: Any) -> dict[str, Row]:
    if not isinstance(section, dict):
        raise ValueError(f"{name} must be a mapping")
    out: dict[str, Row] = {}
    for key, value in section.items():
        if not isinstance(key, str):
            raise ValueError(f"{name} key {key!r} must be a string")
        out[key] = _row(key, value)
    return out


@dataclass(frozen=True)
class Table:
    data: dict[str, Any]
    directories: dict[str, Row]
    files: dict[str, Row]
    exact_only: tuple[str, ...]
    rows_apart: bool = False

    def inherited(self, path: str) -> Row | None:
        best = ""
        for directory in self.directories:
            if path.startswith(directory) and len(directory) > len(best):
                best = directory
        return self.directories[best] if best else None

    def resolve(self, path: str) -> Row | None:
        if path in self.files:
            return self.files[path]
        if any(path.startswith(d) for d in self.exact_only):
            return None
        return self.inherited(path)


def _mapping(text: str, label: str) -> dict[Any, Any]:
    try:
        data = yaml.load(text, Loader=_LOADER)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise ValueError(f"{label}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label}: not a YAML mapping")
    return data


def loads(text: str, label: str = "release classification", rows_text: str | None = None) -> Table:
    data = _mapping(text, label)
    if rows_text is not None:
        rows = _mapping(rows_text, ROWS_REL)
        if set(rows) != set(ROW_KEYS):
            raise ValueError(f"{ROWS_REL} must hold exactly {', '.join(ROW_KEYS)}")
        if both := [k for k in ROW_KEYS if k in data]:
            raise ValueError(f"{label}: {', '.join(both)} belongs in {ROWS_REL} only")
        data = {**data, **rows}
    exact = data.get("exact_only", [])
    if not isinstance(exact, list) or not all(isinstance(e, str) for e in exact):
        raise ValueError("exact_only must be a list of directory strings")
    directories, files = _rows("directories", data.get("directories", {})), _rows("files", data.get("files", {}))
    return Table(data, directories, files, tuple(exact), rows_text is not None)


def load(path: Path | None = None) -> Table:
    target = path if path is not None else _common.ROOT / CONTRACT_REL
    full, rows = target.absolute(), None
    reading = target
    try:
        text = target.read_text(encoding="utf-8")
        if full.parts[-3:] == Path(CONTRACT_REL).parts and (beside := full.parents[2] / ROWS_REL).is_file():
            reading = beside
            rows = beside.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{reading} cannot be read: {exc}") from exc
    try:
        table = loads(text, str(target), rows)
    except RecursionError as exc:
        raise ValueError(f"{target}: nested too deeply to read") from exc
    if not any(key in table.data for key in ROW_KEYS):
        raise ValueError(f"{target}: holds no {', '.join(ROW_KEYS)}, and no {ROWS_REL} stands beside it")
    return table


def _listed(root: Path | None, *options: str) -> set[str]:
    cwd = root if root is not None else _common.ROOT
    result = _common.run(["git", "ls-files", "-z", *options], capture_output=True, cwd=cwd)
    if result.returncode != 0:
        raise ValueError("git ls-files failed")
    return {p for p in result.stdout.decode("utf-8", "replace").split("\0") if p}


def deleted_paths(root: Path | None = None) -> list[str]:
    """Tracked files gone from the working tree; git's answer, so a link to nowhere counts as there."""
    return sorted(_listed(root, "--deleted"))


def tracked_paths(root: Path | None = None) -> list[str]:
    """Every file git knows or would add, as the working tree stands: a tracked file deleted there is left out."""
    return sorted((_listed(root) | _listed(root, "--others", "--exclude-standard")) - set(deleted_paths(root)))


def _kind(row: Row | None) -> str:
    if row is None:
        return "unclassified"
    return row.bucket if row.kind == "bucket" and row.bucket else row.kind


def describe(path: str, row: Row | None) -> str:
    if row is None:
        return f"{path} unclassified"
    if row.kind == "split":
        return f"{path} split:{'+'.join(row.parts)} {row.rec}"
    if row.kind == "candidate":
        return f"{path} candidate:{row.bucket} {row.rec}"
    return f"{path} {row.bucket}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release_table")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--path")
    group.add_argument("--list", dest="kind")
    args = parser.parse_args(argv)
    try:
        table = load()
        listed = tracked_paths() if args.path is None else []
    except (OSError, ValueError) as exc:
        print("release_table: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1
    if args.path is not None:
        print(describe(args.path, table.resolve(args.path)))
        return 0
    for path in listed:
        if _kind(table.resolve(path)) == args.kind:
            print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
