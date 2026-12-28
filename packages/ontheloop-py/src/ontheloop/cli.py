"""The otl command, also reached as python -m ontheloop."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from importlib.metadata import version


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="otl", description="On The Loop command line.")
    parser.add_argument("--version", action="version", version=f"otl {version('ontheloop')}")
    parser.parse_args(argv)
    parser.print_help()
    return 0
