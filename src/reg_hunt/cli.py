"""Command-line entry point for reg-hunt."""

import argparse
from collections.abc import Sequence

from reg_hunt import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reg-hunt",
        description="Regression Hunter: an AI agent that finds which change broke the driver.",
    )
    parser.add_argument("--version", action="version", version=f"reg-hunt {__version__}")
    parser.add_subparsers(dest="command", metavar="<command>")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
    return 0
