"""aws_lambda_function blocks and string locals of a Terraform file, read as code for the deploy-channel check (rec-6949).

Built on the trusted-plan screen's own lexer, so a comment or a string is never read as code. The screen keeps
terraform/personal lexing (validate_trusted_plan_screen); the caller reports a file that does not.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from scripts.ci.terraform_hcl_lexer import Token


@dataclass(frozen=True)
class LambdaFunction:
    label: str
    decoupled: bool
    name: list[Token] | None  # the function_name expression


def _statements(tokens: list[Token]) -> Iterator[list[Token]]:
    """The statements directly in a body: an argument, or a block with everything inside its braces."""
    statement: list[Token] = []
    depth = 0
    for token in tokens:
        if token.kind == "punct":
            depth += (token.text in "{[(") - (token.text in "}])")
        if token.kind != "nl" or depth:
            statement.append(token)
        elif statement:
            yield statement
            statement = []
    if statement:
        yield statement


def _arguments(body: list[Token], name: str) -> list[list[Token]]:
    """The value of every argument called name directly in the body, newlines dropped."""
    return [
        [t for t in s[2:] if t.kind != "nl"]
        for s in _statements(body)
        if len(s) > 2 and s[0].text == name and s[1].text == "="
    ]


def _blocks(body: list[Token], *kind: str) -> Iterator[tuple[list[str], list[Token]]]:
    """(labels, body) of every block directly in the body whose header starts with kind; labels may be quoted or bare."""
    for statement in _statements(body):
        head = next((i for i, t in enumerate(statement) if t.kind == "punct"), len(statement))
        texts = [t.text for t in statement[:head]]
        if head < len(statement) and statement[head].text == "{" and tuple(texts[: len(kind)]) == kind:
            yield texts[len(kind) :], statement[head + 1 : -1]


def _ignores_code_hash(body: list[Token]) -> bool:
    """True when the body's own lifecycle block lists source_code_hash itself, whole, in ignore_changes."""
    for _labels, lifecycle in _blocks(body, "lifecycle"):
        for value in _arguments(lifecycle, "ignore_changes"):
            if value[0].text == "[" and "source_code_hash" in "".join(t.text for t in value[1:-1]).split(","):
                return True
    return False


def lambda_functions(tokens: list[Token]) -> list[LambdaFunction]:
    """Every aws_lambda_function resource of the file, in order; name is None where a block has no function_name."""
    functions = []
    for labels, body in _blocks(tokens, "resource", "aws_lambda_function"):
        name = _arguments(body, "function_name")
        functions.append(LambdaFunction(" ".join(labels), _ignores_code_hash(body), name[0] if name else None))
    return functions


def local_values(tokens: list[Token]) -> dict[str, list[list[Token]]]:
    """Every value each local is given, by name, from the file's locals blocks only."""
    values: dict[str, list[list[Token]]] = {}
    for _labels, body in _blocks(tokens, "locals"):
        for name in dict.fromkeys(s[0].text for s in _statements(body)):
            values.setdefault(name, []).extend(_arguments(body, name))
    return values


def plain_string(value: list[Token]) -> str | None:
    """The value when it is one string with no interpolation, else None."""
    return value[0].text if len(value) == 1 and value[0].kind == "str" and not value[0].subs else None
