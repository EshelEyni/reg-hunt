"""The reg-hunt command: read what was typed, and run that command.

The commands are in apps/cli/commands/, and parser.py says which one runs for what you type.
"""

from collections.abc import Sequence
from pathlib import Path

from dotenv import load_dotenv

from apps.cli.parser import build_parser


def main(argv: Sequence[str] | None = None) -> int:
    load_dotenv(Path(".env"))  # ANTHROPIC_API_KEY from ./.env, if the file exists.
    args = build_parser().parse_args(argv)
    exit_code: int = args.run(args)  # The function parser.py set for this command.
    return exit_code
