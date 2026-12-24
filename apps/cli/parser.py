"""Every command and its options, and which function runs it.

Each command's parser says which function runs it, with `set_defaults(run=...)`.
main() then calls `args.run(args)`. Like an Express router: a route maps to its handler.
"""

import argparse
from datetime import date
from pathlib import Path

from apps.cli import __version__
from apps.cli.commands import dataset, evals, kernel, predict, trace
from libs.agents.methods import METHODS
from libs.data.dataset import DEFAULT_DATASET_PATH, DEFAULT_TEST_CUTOFF
from libs.data.kernel import DEFAULT_KERNEL_DIR
from libs.evals.evaluation import DEFAULT_RUNS_DIR, DEFAULT_SAMPLE_PATH, DEV_SAMPLE_SIZE


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reg-hunt",
        description="Regression Hunter: an AI agent that finds which change broke the driver.",
    )
    parser.add_argument("--version", action="version", version=f"reg-hunt {__version__}")
    _show_help_by_default(parser)
    commands = parser.add_subparsers(metavar="<command>")

    # reg-hunt kernel fetch | stats
    kernel_parser = commands.add_parser("kernel", help="Work with the Linux kernel repository.")
    _show_help_by_default(kernel_parser)
    kernel_actions = kernel_parser.add_subparsers(metavar="<action>")
    fetch = kernel_actions.add_parser(
        "fetch", help="Clone the kernel and check out the mlx5 driver folders."
    )
    _add_repo_option(fetch)
    fetch.set_defaults(run=kernel.fetch)
    stats = kernel_actions.add_parser("stats", help="Count mlx5 commits and Fixes: tags.")
    _add_repo_option(stats)
    stats.set_defaults(run=kernel.stats)

    # reg-hunt dataset build | show
    dataset_parser = commands.add_parser("dataset", help="Build and inspect the test cases.")
    _show_help_by_default(dataset_parser)
    dataset_actions = dataset_parser.add_subparsers(metavar="<action>")
    build = dataset_actions.add_parser("build", help="Turn mlx5 Fixes: commits into cases.")
    _add_repo_option(build)
    _add_dataset_option(build)
    build.add_argument(
        "--cutoff",
        type=date.fromisoformat,
        default=DEFAULT_TEST_CUTOFF.date(),
        help="Fixes that landed on or after this date go to the test split "
        f"(default: {DEFAULT_TEST_CUTOFF.date()}).",
    )
    build.set_defaults(run=dataset.build)
    show = dataset_actions.add_parser("show", help="Print a few cases to review by eye.")
    _add_dataset_option(show)
    show.add_argument("--split", choices=["dev", "test"], help="Only show this split.")
    show.add_argument("-n", type=int, default=5, help="How many cases to show (default: 5).")
    show.add_argument("--seed", type=int, default=0, help="Random seed for picking cases.")
    show.set_defaults(run=dataset.show)

    # reg-hunt predict <case-id>
    predict_parser = commands.add_parser("predict", help="Run one method on one case.")
    predict_parser.add_argument("case_id", help="The case id (the first 12 characters of the fix).")
    predict_parser.add_argument("--method", choices=sorted(METHODS), default="keyword")
    predict_parser.add_argument(
        "--save-trace", type=Path, help="Save the agent's trace to this file."
    )
    _add_repo_option(predict_parser)
    _add_dataset_option(predict_parser)
    predict_parser.set_defaults(run=predict.run)

    # reg-hunt trace <run-name> <case-id>
    trace_parser = commands.add_parser(
        "trace", help="Show an agent's step-by-step record for a case."
    )
    trace_parser.add_argument("name", help="The run name, e.g. claude-v1.")
    trace_parser.add_argument("case_id")
    trace_parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    trace_parser.add_argument(
        "--lines", type=int, default=15, help="Lines of each tool output to show (default: 15)."
    )
    trace_parser.add_argument("--prompt", action="store_true", help="Also show the system prompt.")
    trace_parser.set_defaults(run=trace.show)

    # reg-hunt eval sample | run | report | compare
    eval_parser = commands.add_parser("eval", help="Score methods on a fixed sample of cases.")
    _show_help_by_default(eval_parser)
    eval_actions = eval_parser.add_subparsers(metavar="<action>")

    sample = eval_actions.add_parser("sample", help="Pick the fixed sample of cases.")
    _add_dataset_option(sample)
    sample.add_argument("--out", type=Path, default=DEFAULT_SAMPLE_PATH)
    sample.add_argument("--dev-size", type=int, default=DEV_SAMPLE_SIZE)
    sample.add_argument("--seed", type=int, default=1)
    sample.add_argument("--force", action="store_true", help="Replace an existing sample.")
    sample.set_defaults(run=evals.sample)

    run = eval_actions.add_parser("run", help="Run a method on the sample (resumable).")
    run.add_argument("--method", choices=sorted(METHODS), required=True)
    run.add_argument("--name", required=True, help="Run name, e.g. keyword-v1.")
    run.add_argument("--sample", type=Path, default=DEFAULT_SAMPLE_PATH)
    run.add_argument("--split", choices=["dev", "test"], help="Only run this split.")
    run.add_argument(
        "--all-cases",
        action="store_true",
        help="Run every case in the cases file, not the sample.",
    )
    run.add_argument("--limit", type=int, help="Only run the first N sample cases.")
    run.add_argument(
        "--workers",
        type=int,
        help="Cases at a time. Default: 8, or 1 for the local method (one model, one request).",
    )
    run.add_argument(
        "--budget",
        type=float,
        help="Stop starting new cases once the run has cost this many dollars.",
    )
    run.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    _add_repo_option(run)
    _add_dataset_option(run)
    run.set_defaults(run=evals.run)

    report = eval_actions.add_parser("report", help="Show the scores of a run.")
    report.add_argument("name")
    report.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    report.set_defaults(run=evals.report)

    compare = eval_actions.add_parser("compare", help="Compare two runs case by case.")
    compare.add_argument("name_a")
    compare.add_argument("name_b")
    compare.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    compare.set_defaults(run=evals.compare)
    return parser


def _show_help_by_default(parser: argparse.ArgumentParser) -> None:
    """With no action given (`reg-hunt eval`), print that command's help."""

    def show_help(_: argparse.Namespace) -> int:
        parser.print_help()
        return 0

    parser.set_defaults(run=show_help)


def _add_repo_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--repo",
        type=Path,
        default=DEFAULT_KERNEL_DIR,
        help=f"Path to the kernel clone (default: {DEFAULT_KERNEL_DIR}).",
    )


def _add_dataset_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--path",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help=f"Path to the cases file (default: {DEFAULT_DATASET_PATH}).",
    )
