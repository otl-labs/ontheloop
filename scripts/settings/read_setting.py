"""Stdlib-only reader of one scalar setting from a settings file the caller names (rec-5587).

Run before any venv as `python3 -I scripts/settings/read_setting.py <settings-file> <dotted.key>` (the aws-region CI
step and CloudShell hand-runs), and importable as read_setting(text, key) and main(argv). It reads the block-style
subset of YAML the project settings file uses and fails closed on everything else: exit 2 with one stderr line,
SETTING_MISSING <key> or SETTING_UNREADABLE <file>:<line> <reason>. It prints a value only when PyYAML's safe_load
would read the same plain scalar as a string, so it can never disagree with scripts.settings.load about a type.
The caller supplies the file path; this module derives none from its own location.
"""

from __future__ import annotations

import re
import sys

_KEY = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*):(?: (.*))?$")
_COMMENT = re.compile(r"\s+#.*$")
_BAD_START = "'\"{[&*!|>%@`"
# PyYAML's YAML 1.1 implicit resolvers (yaml/resolver.py): a plain scalar matching any is not a string.
_NON_STRING = tuple(
    re.compile(p)
    for p in (
        r"^(?:yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF)$",
        (
            r"^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?"
            r"|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$"
        ),
        r"^(?:[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$",
        r"^(?:<<)$",
        r"^(?:~|null|Null|NULL|)$",
        (
            r"^(?:[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
            r"|[0-9][0-9][0-9][0-9]-[0-9][0-9]?-[0-9][0-9]?(?:[Tt]|[ \t]+)[0-9][0-9]?:[0-9][0-9]:[0-9][0-9](?:\.[0-9]*)?"
            r"(?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9][0-9])?))?)$"
        ),
        r"^(?:=)$",
    )
)


class SettingReadError(Exception):
    """A refusal; str() is the one stderr line (SETTING_MISSING or SETTING_UNREADABLE)."""


class _Scalar:
    def __init__(self, text: str, line: int) -> None:
        self.text = text
        self.line = line


class _Seq:
    def __init__(self, line: int) -> None:
        self.line = line


class _Map(dict):  # type: ignore[type-arg]
    line = 0


def _unreadable(name: str, line: int, reason: str) -> SettingReadError:
    return SettingReadError(f"SETTING_UNREADABLE {name}:{line} {reason}")


class _Parser:
    def __init__(self, name: str) -> None:
        self.name = name
        self.root = _Map()
        self.stack = [(0, self.root)]
        self.pending: tuple[int, _Map, str, int] | None = None
        self.seq_indent = -1
        self.seen = False

    def bad(self, number: int, reason: str) -> SettingReadError:
        return _unreadable(self.name, number, reason)

    def feed(self, number: int, raw: str) -> None:
        if "\t" in raw:
            raise self.bad(number, "tab character")
        line = raw.strip()
        if not line or line.startswith("#"):
            return
        indent = len(raw) - len(raw.lstrip(" "))
        if line == "..." or line.startswith("--- ") or (line == "---" and self.seen):
            raise self.bad(number, "second document or document marker")
        if line == "---":
            return
        self.seen = True
        if self._in_sequence(indent, line):
            return
        if line == "-" or line.startswith("- "):
            self._open_sequence(number, indent)
            return
        self._mapping_line(number, indent, line)

    def _in_sequence(self, indent: int, line: str) -> bool:
        if self.seq_indent < 0:
            return False
        if indent > self.seq_indent or (indent == self.seq_indent and (line == "-" or line.startswith("- "))):
            return True
        self.seq_indent = -1
        return False

    def _open_sequence(self, number: int, indent: int) -> None:
        if self.pending is None:
            raise self.bad(number, "sequence outside a mapping key")
        self.pending[1][self.pending[2]] = _Seq(number)
        self.seq_indent, self.pending = indent, None

    def _current(self, number: int, indent: int) -> _Map:
        while len(self.stack) > 1 and indent < self.stack[-1][0]:
            self.stack.pop()
        if indent > self.stack[-1][0]:
            if self.pending is None or self.pending[0] >= indent:
                raise self.bad(number, "unexpected indentation")
            child = _Map()
            child.line = self.pending[3]
            self.pending[1][self.pending[2]] = child
            self.stack.append((indent, child))
        return self.stack[-1][1]

    def _mapping_line(self, number: int, indent: int, line: str) -> None:
        match = _KEY.match(_COMMENT.sub("", line))
        if match is None:
            raise self.bad(number, "not a plain `key: value` line")
        key, value = match.group(1), (match.group(2) or "").strip()
        current = self._current(number, indent)
        if key in current:
            raise self.bad(number, f"repeated key {key}")
        self.pending = None
        if value == "":
            current[key] = _Scalar("", number)
            self.pending = (indent, current, key, number)
            return
        if value[0] in _BAD_START or value.startswith("? "):
            raise self.bad(number, "quoted, flow, anchor, alias, tag or block-scalar form")
        if ": " in value or value.endswith(":"):
            raise self.bad(number, "nested mapping on one line")
        current[key] = _Scalar(value, number)


def _parse(text: str, name: str) -> _Map:
    parser = _Parser(name)
    for number, raw in enumerate(text.splitlines(), start=1):
        parser.feed(number, raw)
    return parser.root


def read_setting(text: str, key: str, name: str = "settings") -> str:
    node = _parse(text, name)
    parts = key.split(".")
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, _Map):
            raise SettingReadError(f"SETTING_MISSING {key}")
        node = child
    leaf = node.get(parts[-1])
    if leaf is None:
        raise SettingReadError(f"SETTING_MISSING {key}")
    if isinstance(leaf, (_Map, _Seq)):
        raise _unreadable(name, leaf.line, f"{key} is a mapping or sequence, not a scalar")
    if any(pattern.match(leaf.text) for pattern in _NON_STRING):
        raise _unreadable(name, leaf.line, f"{key} is not a plain string scalar")
    return leaf.text


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("SETTING_UNREADABLE arguments:0 usage: read_setting.py <settings-file> <dotted.key>", file=sys.stderr)
        return 2
    path, key = argv
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"SETTING_UNREADABLE {path}:0 {type(exc).__name__}", file=sys.stderr)
        return 2
    try:
        value = read_setting(text, key, path)
    except SettingReadError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(value)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
