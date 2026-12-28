#!/usr/bin/env python3
"""Closed grammar of the arguments a screened Terraform root may hold (Decision 238 cl.4).

terraform_hcl_screen.py names constructs it refuses. This module works the other way round: every token of a screened
file must belong to a block header or an argument, and an argument passes only when its whole expression parses under the
grammar below and every value it reads is on the root's policy row (terraform_hcl_screen_policy.py). A statement that
carries a protected value passes only word for word, from the row's fixed_statements. Anything else is refused with a
rule id and a line number.

  value      a literal, "text ${value}", [value, ...], {literal_key = value}, [for name in value : value],
             jsonencode(), flatten(), length(), file() and try() in their one form, or a listed reference
  key step   .name, ["literal"], [0] or [var.X] with X in index_variables
  number     + - * / and ceil() over number literals, and over locals and listed arguments written as numbers
  condition  values joined by comparison and logical operators; jsondecode(), regex() and can() as well
  names      addresses and argument names Terraform never evaluates (depends_on, moved, ignore_changes and so on)

Stdlib only; it never evaluates an expression.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from scripts.ci.terraform_hcl_lexer import LexRefusal, Token, lex
from scripts.ci.terraform_hcl_screen_policy import Policy

VALUE_CALLS = frozenset({"jsonencode", "flatten", "length"})
CONDITION_CALLS = VALUE_CALLS | {"jsondecode", "regex", "can"}
COMMON_READS = frozenset({"arn", "id", "name"})
# Block names from the outermost in, then the argument name.
CONDITIONS = frozenset(
    {
        ("resource", "lifecycle", "precondition", "condition"),
        ("resource", "lifecycle", "postcondition", "condition"),
        ("variable", "validation", "condition"),
    }
)
NAMES = frozenset(
    {
        ("resource", "depends_on"),
        ("data", "depends_on"),
        ("output", "depends_on"),
        ("resource", "lifecycle", "ignore_changes"),
        ("moved", "from"),
        ("moved", "to"),
        ("removed", "from"),
        ("import", "to"),
    }
)
TYPES = frozenset({("variable", "type")})
_TYPE_WORDS = frozenset({"string", "number", "bool", "list", "set", "map"})
_JOINERS = frozenset({"==", "!=", "<", ">", "<=", ">=", "&&", "||"})
_ARITHMETIC = frozenset({"+", "-", "*", "/"})
_LITERALS = frozenset({"true", "false", "null"})
_NUMBER = re.compile(r"[0-9]+(\.[0-9]+)?")

Finding = tuple[str, str, int]  # rule, file, line
Item = tuple[str, str]  # token kind, token text
Key = tuple[str, str]  # block address, argument name


class _Refuse(Exception):
    def __init__(self, rule: str, line: int) -> None:
        super().__init__(rule)
        self.rule = rule
        self.line = line


@dataclass(frozen=True)
class Statement:
    file: str
    blocks: tuple[tuple[str, ...], ...]  # header words of each enclosing block, outermost first
    name: str
    line: int
    tokens: tuple[Token, ...]  # the expression, without newlines

    @property
    def key(self) -> Key:
        return "/".join(".".join(words) for words in self.blocks), self.name

    @property
    def context(self) -> tuple[str, ...]:
        return (*(words[0] for words in self.blocks), self.name)

    @property
    def text(self) -> tuple[Item, ...]:
        return tuple((t.kind, t.text) for t in self.tokens)


@dataclass
class _Root:
    policy: Policy
    fixed: dict[Key, tuple[Item, ...]]
    statements: dict[Key, Statement] = field(default_factory=dict)
    numbers: set[Key] = field(default_factory=set)  # arguments already found to be written as numbers


def _depth_change(tok: Token) -> int:
    return (tok.text in ("{", "[", "(")) - (tok.text in ("}", "]", ")")) if tok.kind == "punct" else 0


def _expression_end(tokens: list[Token], start: int) -> int:
    """Index of the newline or closing brace, outside every bracket, that ends the expression at start."""
    depth = 0
    for i in range(start, len(tokens)):
        if depth == 0 and (tokens[i].kind, tokens[i].text) in (("nl", "\n"), ("punct", "}")):
            return i
        depth += _depth_change(tokens[i])
    return len(tokens)


def statements(file: str, tokens: list[Token]) -> list[Statement]:
    """Every argument of every block; a token that belongs to neither a block header nor an argument is refused."""
    out: list[Statement] = []
    blocks: list[tuple[str, ...]] = []
    header: list[Token] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        named = bool(header) and header[0].kind == "ident"
        if tok.kind == "ident" or (tok.kind == "str" and not tok.subs):
            header.append(tok)
        elif tok.kind == "punct" and tok.text == "{" and named:
            blocks.append(tuple(t.text for t in header))
            header = []
        elif tok.kind == "punct" and tok.text == "=" and named and len(header) == 1 and blocks:
            end = _expression_end(tokens, i + 1)
            expression = tuple(t for t in tokens[i + 1 : end] if t.kind != "nl")
            out.append(Statement(file, tuple(blocks), header[0].text, tok.line, expression))
            header = []
            i = end
            continue
        elif tok.kind == "punct" and tok.text == "}" and blocks and not header:
            blocks.pop()
        elif tok.kind != "nl" or header:
            raise _Refuse("statement_form", tok.line)
        i += 1
    return out


class _Parser:
    def __init__(self, root: _Root, tokens: tuple[Token, ...], line: int, names: tuple[str, ...] = ()) -> None:
        self.root = root
        self.tokens = tokens
        self.line = line
        self.names = names  # the for names in scope
        self.calls = VALUE_CALLS
        self.i = 0

    def _at(self, offset: int = 0) -> Item:
        i = self.i + offset
        return (self.tokens[i].kind, self.tokens[i].text) if i < len(self.tokens) else ("end", "")

    def _here(self) -> int:
        return self.tokens[self.i].line if self.i < len(self.tokens) else self.line

    def _refuse(self, rule: str) -> _Refuse:
        return _Refuse(rule, self._here())

    def _take(self, item: Item, rule: str = "expression_form") -> None:
        if self._at() != item:
            raise self._refuse(rule)
        self.i += 1

    def _plain(self) -> bool:
        """At a string without interpolation."""
        return self._at()[0] == "str" and not self.tokens[self.i].subs

    def _number(self, offset: int = 0) -> bool:
        kind, text = self._at(offset)
        return kind == "number" and _NUMBER.fullmatch(text) is not None

    def _path(self, length: int, rule: str = "value_not_listed") -> tuple[str, ...]:
        """Consume name.name.name with exactly length names."""
        names = [self._at(2 * k) for k in range(length)]
        dots = [self._at(2 * k + 1) for k in range(length - 1)]
        if any(kind != "ident" for kind, _ in names) or any(d != ("punct", ".") for d in dots):
            raise self._refuse(rule)
        self.i += 2 * length - 1
        return tuple(text for _, text in names)

    def end(self) -> None:
        if self.i < len(self.tokens):
            raise self._refuse("expression_form")

    # -- whole arguments

    def argument(self) -> None:
        """A value, or arithmetic over numbers."""
        numeric = self._at() in (("ident", "ceil"), ("punct", "("))
        if not numeric:
            self.value()
        if numeric or (self._at()[0] == "punct" and self._at()[1] in _ARITHMETIC):
            self.i = 0
            self.number(())
        self.end()

    def condition(self) -> None:
        self.calls = CONDITION_CALLS
        self._joined()
        self.end()

    def static_names(self) -> None:
        """One address or argument name, or a list of them."""
        listed = self._at() == ("punct", "[")
        self.i += listed
        while True:
            if self._at()[0] != "ident":
                raise self._refuse("expression_form")
            self.i += 1
            self._steps()
            if not listed:
                break
            if self._at() == ("punct", ","):
                self.i += 1
            if self._at() == ("punct", "]"):
                self.i += 1
                break
        self.end()

    def static_type(self) -> None:
        """string, or list(string)."""
        depth = 0
        while self._at(1) == ("punct", "("):
            self._type_word()
            self.i += 1
            depth += 1
        self._type_word()
        for _ in range(depth):
            self._take(("punct", ")"))
        self.end()

    def _type_word(self) -> None:
        if self._at()[0] != "ident" or self._at()[1] not in _TYPE_WORDS:
            raise self._refuse("expression_form")
        self.i += 1

    # -- values

    def _joined(self) -> None:
        while True:
            while self._at() == ("punct", "!"):
                self.i += 1
            if self._at() == ("punct", "("):
                self.i += 1
                self._joined()
                self._take(("punct", ")"))
            else:
                self.value()
            if self._at()[0] != "punct" or self._at()[1] not in _JOINERS:
                return
            self.i += 1

    def value(self) -> None:
        kind, text = self._at()
        if kind == "str":
            self._string()
        elif self._number():
            self.i += 1
        elif (kind, text) == ("punct", "-") and self._number(1):
            self.i += 2
        elif (kind, text) == ("punct", "["):
            self._list()
        elif (kind, text) == ("punct", "{"):
            self._object()
        elif kind != "ident":
            raise self._refuse("expression_form")
        elif self._at(1) == ("punct", "("):
            self._call(text)
        elif text in _LITERALS:
            self.i += 1
        else:
            self._reference(text)
        self._steps()

    def _string(self) -> None:
        for sub in self.tokens[self.i].subs:
            inner = _Parser(self.root, tuple(t for t in sub if t.kind != "nl"), self._here(), self.names)
            inner.value()
            inner.end()
        self.i += 1

    def _items(self, close: str) -> None:
        while self._at() != ("punct", close):
            self.value()
            if self._at() != ("punct", close):
                self._take(("punct", ","))
        self.i += 1

    def _list(self) -> None:
        self.i += 1
        if self._at() != ("ident", "for"):
            self._items("]")
            return
        self.i += 1
        kind, name = self._at()
        if kind != "ident":
            raise self._refuse("expression_form")
        self.i += 1
        self._take(("ident", "in"))
        self.value()
        self._take(("punct", ":"))
        outer, self.names = self.names, (*self.names, name)
        self.value()
        self.names = outer
        self._take(("punct", "]"))

    def _object(self) -> None:
        self.i += 1
        while self._at() != ("punct", "}"):
            if not (self._at()[0] == "ident" or self._plain()) or self._at(1) not in (("punct", "="), ("punct", ":")):
                raise self._refuse("object_key_form")
            self.i += 2
            self.value()
            if self._at() == ("punct", ","):
                self.i += 1
        self.i += 1

    def _call(self, name: str) -> None:
        if name == "file":
            self._file()
        elif name == "try":
            self._config_value()
        elif name in self.calls:
            self.i += 2
            self._items(")")
        else:
            raise self._refuse("call_form")

    def _file(self) -> None:
        """file("a path on the row")"""
        self._take(("ident", "file"), "call_form")
        self._take(("punct", "("), "call_form")
        if self._at()[0] != "str" or self._at()[1] not in self.root.policy.file_paths:
            raise self._refuse("call_form")
        self.i += 1
        self._take(("punct", ")"), "call_form")

    def _config_value(self) -> None:
        """try(yamldecode(file("a path on the row")).key, literal)"""
        for item in (("ident", "try"), ("punct", "("), ("ident", "yamldecode"), ("punct", "(")):
            self._take(item, "call_form")
        self._file()
        self._take(("punct", ")"), "call_form")
        self._steps()
        self._take(("punct", ","), "call_form")
        if not (self._plain() or self._number() or (self._at()[0] == "ident" and self._at()[1] in _LITERALS)):
            raise self._refuse("call_form")
        self.i += 1
        self._take(("punct", ")"), "call_form")

    def _steps(self) -> None:
        while self._at() in (("punct", "."), ("punct", "[")):
            if self._at() == ("punct", ".") and self._at(1)[0] == "ident":
                self.i += 2
                continue
            self._take(("punct", "["), "index_form")
            if self._plain() or self._number():
                self.i += 1
            else:
                root, name = self._path(2, "index_form")
                if root != "var" or name not in self.root.policy.index_variables:
                    raise self._refuse("index_form")
            self._take(("punct", "]"), "index_form")

    def _reference(self, first: str) -> None:
        line = self._here()
        policy = self.root.policy
        if first in self.names:
            self.i += 1
            return
        if first == "var":
            listed = self._path(2)[1] in policy.open_variables
        elif first == "local":
            key = ("locals", self._path(2)[1])
            listed = key in self.root.statements and key not in self.root.fixed
        elif first == "path":
            listed = self._path(2)[1] == "module"
        elif first == "data":
            _, kind, _, attribute = self._path(4)
            listed = f"data.{kind}.{attribute}" in policy.readable
        else:
            kind, _, attribute = self._path(3)
            common = kind in policy.resource_types and attribute in COMMON_READS
            listed = common or f"{kind}.{attribute}" in policy.readable
        if not listed:
            raise _Refuse("value_not_listed", line)

    # -- numbers

    def number(self, seen: tuple[Key, ...]) -> None:
        while True:
            self._term(seen)
            if self._at()[0] != "punct" or self._at()[1] not in _ARITHMETIC:
                return
            self.i += 1

    def _term(self, seen: tuple[Key, ...]) -> None:
        if self._at() == ("punct", "-"):
            self.i += 1
        if self._number():
            self.i += 1
        elif self._at() == ("punct", "(") or (self._at(), self._at(1)) == (("ident", "ceil"), ("punct", "(")):
            self.i += 1 if self._at() == ("punct", "(") else 2
            self.number(seen)
            self._take(("punct", ")"), "arithmetic_form")
        else:
            self._number_read(seen)

    def _number_read(self, seen: tuple[Key, ...]) -> None:
        """A local or a listed resource argument whose own text in the screened files is a number."""
        line = self._here()
        if self._at() == ("ident", "local"):
            key = ("locals", self._path(2, "arithmetic_form")[1])
        else:
            kind, name, attribute = self._path(3, "arithmetic_form")
            key = (f"resource.{kind}.{name}", attribute)
            if f"{kind}.{attribute}" not in self.root.policy.readable:
                raise _Refuse("arithmetic_form", line)
        if key in self.root.numbers:
            return
        definition = self.root.statements.get(key)
        if definition is None or key in seen:
            raise _Refuse("arithmetic_form", line)
        inner = _Parser(self.root, definition.tokens, definition.line)
        try:
            inner.number((*seen, key))
            inner.end()
        except _Refuse:
            raise _Refuse("arithmetic_form", line) from None
        self.root.numbers.add(key)


def _check(statement: Statement, root: _Root) -> None:
    if root.fixed.get(statement.key) == statement.text:
        return
    parser = _Parser(root, statement.tokens, statement.line)
    if statement.context in CONDITIONS:
        parser.condition()
    elif statement.context in NAMES:
        parser.static_names()
    elif statement.context in TYPES:
        parser.static_type()
    else:
        parser.argument()


def tree_findings(files: dict[str, str], policy: Policy) -> list[Finding]:
    """Findings over every .tf file the pull request supplies."""
    out: list[Finding] = []
    found: list[Statement] = []
    for name in sorted(files):
        if name.endswith(".tf") and name not in policy.main_only_files:
            try:
                found += statements(name, lex(files[name]))
            except (LexRefusal, _Refuse) as exc:
                out.append((exc.rule, name, exc.line))
    fixed = {
        (block, name): tuple((t.kind, t.text) for t in lex(text) if t.kind != "nl")
        for block, name, text in policy.fixed_statements
    }
    root = _Root(policy, fixed, {s.key: s for s in found})
    for statement in found:
        try:
            _check(statement, root)
        except _Refuse as exc:
            out.append((exc.rule, statement.file, exc.line))
    return out
