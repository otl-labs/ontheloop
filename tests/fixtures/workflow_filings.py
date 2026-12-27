"""The (source, acceptance) of every rec a workflow step files itself, with registry lookups resolved."""

from __future__ import annotations

import ast
import re

from scripts.ops_portal.acceptance_lint import registered_probe

_HEREDOC = re.compile(r"<< *'(\w+)'\n(.*?)\n\1\b", re.DOTALL)
_LOOKUP = re.compile(r"registered_probe\('([\w-]+)', '(--[\w-]+)'\)")


def _text(node: ast.expr) -> str:
    """A string literal, or an f-string whose only calls are registered_probe with literal arguments."""
    if isinstance(node, ast.JoinedStr):
        return "".join(_text(part) for part in node.values)
    if isinstance(node, ast.FormattedValue):
        call = node.value
        assert isinstance(call, ast.Call) and ast.unparse(call.func) == "registered_probe", ast.unparse(node)
        return registered_probe(*(ast.literal_eval(arg) for arg in call.args))
    return str(ast.literal_eval(node))


def _python_filings(body: str) -> list[tuple[str, str]]:
    found = []
    for node in ast.walk(ast.parse(body)):
        if isinstance(node, ast.Dict):
            fields = {key.value: value for key, value in zip(node.keys, node.values) if isinstance(key, ast.Constant)}
            if {"source", "acceptance"} <= set(fields):
                found.append((_text(fields["source"]), _text(fields["acceptance"])))
    return found


def _shell_filings(run: str, lookups: str) -> list[tuple[str, str]]:
    sources = set(re.findall(r"--source ([\w-]+)", run))
    values = re.findall(r"--acceptance \"([^\"]+)\"", run) + re.findall(r"--acceptance '([^']+)'", run)
    if not values:
        return []
    assert len(sources) == 1, f"one filing source per step, found {sorted(sources)}"
    source = sources.pop()
    lookup = _LOOKUP.search(lookups)
    if lookup:
        assert values == ["$probe $1"] and lookup.group(1) == source, values
        values = [f"{registered_probe(*lookup.groups())} {state}" for state in re.findall(r"\bfile_rec ([\w-]+) --", run)]
        assert values, "the filing helper is never called"
    return [(source, value) for value in values]


def step_filings(run: str) -> list[tuple[str, str]]:
    """Every (source, acceptance) one `run:` body files through the ops portal, shell or inline Python."""
    if "ops_data_portal" not in run:
        return []
    bodies = [match.group(2) for match in _HEREDOC.finditer(run)]
    return _shell_filings(_HEREDOC.sub("", run), run) + [filing for body in bodies for filing in _python_filings(body)]
