"""_workflow_name_scan (rec-6727): which uses of the secrets and vars contexts are reads, and which fail."""

from __future__ import annotations

import pytest

from scripts.checks.contracts._workflow_name_scan import scan


def _scan(text: str) -> tuple[dict[tuple[str, str], str], list[str]]:
    return scan({"w.yml": text})


@pytest.mark.parametrize(
    ("text", "read"),
    [
        ("a: ${{ secrets.KEY }}", ("secrets", "KEY")),
        ("a: ${{ secrets['KEY'] }}", ("secrets", "KEY")),
        ("if: vars.FLAG == 'true'", ("vars", "FLAG")),
        ("if: ${{ vars.FLAG }}", ("vars", "FLAG")),
        ("run: |\n  x\n  echo ${{ format('{0}', vars.FLAG) }}", ("vars", "FLAG")),
        ("a: [b, {c: 'x${{ secrets.KEY || 1 }}y'}]", ("secrets", "KEY")),
        ("${{ vars.FLAG }}: a", ("vars", "FLAG")),
        ("a: \"${{ format('{{0}} {0}', secrets.KEY) }}\"", ("secrets", "KEY")),
        ("a: \"${{ format('}}{0}', vars.FLAG) }}\"", ("vars", "FLAG")),
    ],
)
def test_finds_a_read(text: str, read: tuple[str, str]) -> None:
    reads, findings = _scan(text)
    assert list(reads) == [read] and findings == []


def test_a_read_names_its_line() -> None:
    assert _scan("a: 1\nb: ${{ secrets.KEY }}\n")[0] == {("secrets", "KEY"): "w.yml:2"}


def test_a_read_in_a_block_scalar_names_its_own_line() -> None:
    assert _scan("run: |\n  x\n  y\n  z ${{ secrets.KEY }}\n")[0] == {("secrets", "KEY"): "w.yml:4"}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "# ${{ secrets.KEY }}\na: 1",
        "description: the caller passes secrets.KEY",
        "if: steps.tfvars.outcome == 'success'",
        "if: steps.vars.outputs.x && inputs.secrets.y",
        "a: ${{ contains(github.ref, 'secrets.KEY') }}",
        "on: {workflow_call: {secrets: {KEY: {required: true}}}}",
        "jobs: {a: {uses: ./.github/workflows/b.yml, secrets: inherit}}",
    ],
)
def test_ignores_what_is_no_read(text: str) -> None:
    assert _scan(text) == ({}, [])


@pytest.mark.parametrize(
    "text",
    [
        "a: ${{ secrets[matrix.key] }}",
        "a: ${{ secrets[format('{0}', matrix.key)] }}",
        "a: ${{ toJSON(secrets) }}",
        "a: ${{ secrets.* }}",
        "a: ${{ secrets.key }}",
        "a: ${{ Secrets.KEY }}",
        "a: ${{ vars['a' ] }}",
        "if: contains(toJSON(vars), 'x')",
        "jobs: {a: {uses: other/repo/.github/workflows/b.yml@v1, secrets: inherit}}",
        'a: "${{ secrets.KEY"',
        'a: "${{' + " ''" * 40 + '"',
        'a: "${{' + "''" * 40 + '"',
        "a: [",
    ],
)
def test_a_use_that_hides_its_name_fails(text: str) -> None:
    reads, findings = _scan(text)
    assert reads == {} and len(findings) == 1
