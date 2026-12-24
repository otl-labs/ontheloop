"""Which GitHub Actions secrets and repository variables this repository's workflows and actions read (rec-6727).

A read is secrets.NAME, vars.NAME or the index form with a literal name, inside ${{ }} or in an if: value of the parsed YAML.
Comments and prose are not expressions, so they are no reads, and steps.tfvars.outcome names neither context.
A use whose name cannot be known fails: a computed index, the whole context (toJSON(secrets), secrets.*), a name not in upper
case, and secrets: inherit to a workflow outside this repository, which could read any of them.
Not seen: a read through GitHub's API or command line, and a name nobody has set, which evaluates to an empty string.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping

import yaml

CONTEXTS = ("secrets", "vars")
_EXPRESSION = re.compile(r"\$\{\{((?:'(?:[^']|'')*'|[^'])*?)\}\}", re.S)  # a }} inside a literal does not end it
_TOKEN = re.compile(r"'(?:[^']|'')*'|[A-Za-z_][\w-]*|[^\s\w]")
_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")


def _scalars(node: yaml.Node, key: str = "") -> Iterator[tuple[str, yaml.ScalarNode]]:
    """Each scalar with the mapping key it is the value of; keys are scalars with no key of their own."""
    if isinstance(node, yaml.ScalarNode):
        yield key, node
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            yield from _scalars(item)
    elif isinstance(node, yaml.MappingNode):
        for name, value in node.value:
            yield from _scalars(name)
            yield from _scalars(value, name.value if isinstance(name, yaml.ScalarNode) else "")


def _names(expression: str) -> Iterator[tuple[str, str | None]]:
    """Each context use as (context, name); the name is None when the expression does not say it."""
    tokens = _TOKEN.findall(expression)
    for at, token in enumerate(tokens):
        if token.lower() not in CONTEXTS or tokens[at - 1 : at] == ["."]:
            continue
        rest = [*tokens[at + 1 : at + 4], "", "", ""]
        name = (
            rest[1]
            if rest[0] == "."
            else rest[1].strip("'")
            if rest[0] == "[" and rest[2] == "]" and rest[1][:1] == "'"
            else ""
        )
        yield token.lower(), name if token.islower() and _NAME.fullmatch(name) else None


def _foreign_inherits(root: yaml.Node) -> Iterator[yaml.Node]:
    """Each secrets: inherit in a mapping whose uses: is not a workflow file of this repository."""
    for value in root.value if isinstance(root, (yaml.SequenceNode, yaml.MappingNode)) else ():
        for child in value if isinstance(value, tuple) else (value,):
            yield from _foreign_inherits(child)
    if isinstance(root, yaml.MappingNode):
        pairs = {k.value: v for k, v in root.value if isinstance(k, yaml.ScalarNode)}
        given, uses = pairs.get("secrets"), pairs.get("uses")
        local = isinstance(uses, yaml.ScalarNode) and uses.value.startswith("./")
        if isinstance(given, yaml.ScalarNode) and given.value == "inherit" and not local:
            yield given


def scan(texts: Mapping[str, str]) -> tuple[dict[tuple[str, str], str], list[str]]:
    """Return where each (context, name) is first read, as file:line, and a finding for each use that hides its name."""
    reads: dict[tuple[str, str], str] = {}
    findings = []
    for rel, text in sorted(texts.items()):
        try:
            root = yaml.compose(text, Loader=yaml.SafeLoader)
        except yaml.YAMLError as exc:
            findings.append(f"{rel} does not parse: {exc}")
            continue
        if root is None:
            continue
        for key, scalar in _scalars(root):
            line = scalar.start_mark.line + 1
            if "${{" in _EXPRESSION.sub("", scalar.value):
                findings.append(f"{rel}:{line} has an expression with no end, so its reads are unknown")
            whole = key == "if" and "${{" not in scalar.value
            found = [(0, scalar.value)] if whole else [(m.start(), m[1]) for m in _EXPRESSION.finditer(scalar.value)]
            for start, expression in found:
                # only a literal block keeps the file's lines, which begin one below its indicator
                at = f"{rel}:{line + 1 + scalar.value[:start].count(chr(10)) if scalar.style == '|' else line}"
                for context, name in _names(expression):
                    if name is None:
                        findings.append(f"{at} uses {context} without one upper-case literal name: name the one it reads")
                    else:
                        reads.setdefault((context, name), at)
        for node in _foreign_inherits(root):
            findings.append(
                f"{rel}:{node.start_mark.line + 1} hands every secret to a workflow outside this repository: pass each by name"
            )
    return reads, findings
