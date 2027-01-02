"""Full-tier steps and command-line modes that only this repository has (rec-5820).

scripts/validate.py loads this module by name and runs without it where it does not ship. Bodies are imported when they are
called, so `--terraform-only` needs nothing beyond pyyaml and pydantic.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from scripts.checks import registry


def _terraform_checks(failed: list[str]) -> None:
    from scripts.checks import _terraform  # noqa: PLC0415

    _terraform.run_terraform_checks(failed)


def _ensure_fresh_dq(failed: list[str]) -> None:
    from scripts.checks import _data_quality  # noqa: PLC0415

    _data_quality.ensure_fresh_dq_results(failed)


STEPS = {"terraform_checks": _terraform_checks, "ensure_fresh_dq": _ensure_fresh_dq}


def enable_range_legs() -> None:
    from scripts.checks import _range_legs, validation_result  # noqa: PLC0415

    validation_result.enable_range_legs(_range_legs.wrap)


def with_early_reads(steps: Sequence[registry.Step]) -> Iterator[registry.Step]:
    """The steps in order. Before the first check it starts the type check's read, if that check is among them."""
    first_check = next((step for step in steps if step.kind == "check"), None)
    for step in steps:
        if step is first_check and any(waiting.name == "validate_mypy_changed" for waiting in steps):
            from scripts.checks.typing import validate_mypy_changed  # noqa: PLC0415

            validate_mypy_changed.start_early()
        yield step


def add_modes(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--terraform-only",
        action="store_true",
        help="Run ONLY the credential-free terraform gate (init -backend=false + validate + fmt -check) "
        "for terraform/ and terraform/personal/. Used by the terraform-validate CI job; no AWS creds needed.",
    )


def selected_mode(args: argparse.Namespace) -> str | None:
    return "terraform-only" if args.terraform_only else None


def run_mode(mode: str, failed: list[str]) -> None:
    from scripts.checks import _terraform  # noqa: PLC0415

    {"terraform-only": _terraform.run_terraform_creds_free}[mode](failed)
