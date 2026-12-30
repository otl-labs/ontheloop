"""Full-tier steps and command-line modes that only this repository has (rec-5820).

scripts/validate.py loads this module by name and runs without it where it does not ship. Bodies are imported when they are
called, so `--terraform-only` needs nothing beyond pyyaml and pydantic.
"""

from __future__ import annotations

import argparse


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
