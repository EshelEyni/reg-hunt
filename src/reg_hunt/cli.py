"""Command-line entry point for reg-hunt."""

import argparse
import random
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from pathlib import Path

from dotenv import load_dotenv

from reg_hunt import __version__
from reg_hunt.dataset import (
    DEFAULT_DATASET_PATH,
    DEFAULT_TEST_CUTOFF,
    DropReason,
    build_cases,
    load_cases,
    save_cases,
)
from reg_hunt.evaluation import (
    DEFAULT_RUNS_DIR,
    DEFAULT_SAMPLE_PATH,
    DEV_SAMPLE_SIZE,
    ScoredPrediction,
    format_compare,
    format_report,
    load_results,
    load_sample,
    make_sample,
    run_eval,
    save_sample,
)
from reg_hunt.git import GitError
from reg_hunt.kernel import (
    DEFAULT_KERNEL_DIR,
    Commit,
    fetch_kernel,
    history_stats,
    iter_commits,
)
from reg_hunt.methods import METHODS
from reg_hunt.prediction import answer_rank
from reg_hunt.tools import GitTools
from reg_hunt.trace import format_trace, load_trace, save_trace, trace_path
from reg_hunt.world.mutations import BugKind
from reg_hunt.world.world import DEFAULT_WORLD_DIR, World

SAMPLE_SIZE = 3


# Service name -> (module in reg_hunt.services, default port)
SERVICES = {
    "world": ("world_api", 8001),
    "knowledge": ("knowledge_api", 8002),
    "hunter": ("hunter_api", 8003),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reg-hunt",
        description="Regression Hunter: an AI agent that finds which change broke the driver.",
    )
    parser.add_argument("--version", action="version", version=f"reg-hunt {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="<command>")

    kernel = commands.add_parser("kernel", help="Work with the Linux kernel repository.")
    kernel_commands = kernel.add_subparsers(dest="kernel_command", metavar="<action>")
    for name, help_text in [
        ("fetch", "Clone the kernel and check out the mlx5 driver folders."),
        ("stats", "Count mlx5 commits and Fixes: tags."),
    ]:
        sub = kernel_commands.add_parser(name, help=help_text)
        _add_repo_argument(sub)

    dataset = commands.add_parser("dataset", help="Build and inspect the test cases.")
    dataset_commands = dataset.add_subparsers(dest="dataset_command", metavar="<action>")
    build = dataset_commands.add_parser("build", help="Turn mlx5 Fixes: commits into cases.")
    _add_repo_argument(build)
    _add_dataset_argument(build)
    build.add_argument(
        "--cutoff",
        type=date.fromisoformat,
        default=DEFAULT_TEST_CUTOFF.date(),
        help="Fixes that landed on or after this date go to the test split "
        f"(default: {DEFAULT_TEST_CUTOFF.date()}).",
    )
    show = dataset_commands.add_parser("show", help="Print a few cases to review by eye.")
    _add_dataset_argument(show)
    show.add_argument("--split", choices=["dev", "test", "world"], help="Only show this split.")
    show.add_argument("-n", type=int, default=5, help="How many cases to show (default: 5).")
    show.add_argument("--seed", type=int, default=0, help="Random seed for picking cases.")

    predict = commands.add_parser("predict", help="Run one method on one case.")
    predict.add_argument("case_id", help="The case id (the first 12 characters of the fix).")
    predict.add_argument("--method", choices=sorted(METHODS), default="keyword")
    predict.add_argument("--save-trace", type=Path, help="Save the agent's trace to this file.")
    _add_repo_argument(predict)
    _add_dataset_argument(predict)

    world = commands.add_parser("world", help="The mock world: a fake team that plants bugs.")
    world_commands = world.add_subparsers(dest="world_command", required=True)
    init = world_commands.add_parser("init", help="Start a new world on the newest kernel commit.")
    init.add_argument("--seed", type=int, default=1)
    init.add_argument("--force", action="store_true", help="Replace an existing world.")
    tick = world_commands.add_parser("tick", help="Move the world forward: commits, then CI.")
    tick.add_argument("-n", type=int, default=1, help="How many ticks (default: 1).")
    plant = world_commands.add_parser("plant", help="Plant one bug now.")
    plant.add_argument("--kind", choices=[kind.value for kind in BugKind])
    world_commands.add_parser("status", help="Show the world's state.")
    world_commands.add_parser("log", help="List the world's commits, marking the bugs.")
    for sub in world_commands.choices.values():
        _add_repo_argument(sub)
        sub.add_argument("--world-dir", type=Path, default=DEFAULT_WORLD_DIR)

    serve = commands.add_parser("serve", help="Run one of the app's HTTP services.")
    serve.add_argument("service", choices=sorted(SERVICES))
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, help="Default: world 8001, knowledge 8002, hunter 8003.")

    trace = commands.add_parser("trace", help="Show an agent's step-by-step record for a case.")
    trace.add_argument("name", help="The run name, e.g. claude-v1.")
    trace.add_argument("case_id")
    trace.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    trace.add_argument(
        "--lines", type=int, default=15, help="Lines of each tool output to show (default: 15)."
    )
    trace.add_argument("--prompt", action="store_true", help="Also show the system prompt.")

    evals = commands.add_parser("eval", help="Score methods on a fixed sample of cases.")
    eval_commands = evals.add_subparsers(dest="eval_command", metavar="<action>")
    sample = eval_commands.add_parser("sample", help="Pick the fixed sample of cases.")
    _add_dataset_argument(sample)
    sample.add_argument("--out", type=Path, default=DEFAULT_SAMPLE_PATH)
    sample.add_argument("--dev-size", type=int, default=DEV_SAMPLE_SIZE)
    sample.add_argument("--seed", type=int, default=1)
    sample.add_argument("--force", action="store_true", help="Replace an existing sample.")

    run = eval_commands.add_parser("run", help="Run a method on the sample (resumable).")
    run.add_argument("--method", choices=sorted(METHODS), required=True)
    run.add_argument("--name", required=True, help="Run name, e.g. keyword-v1.")
    run.add_argument("--sample", type=Path, default=DEFAULT_SAMPLE_PATH)
    run.add_argument("--split", choices=["dev", "test", "world"], help="Only run this split.")
    run.add_argument(
        "--all-cases",
        action="store_true",
        help="Run every case in the cases file, not the sample (use for world cases).",
    )
    run.add_argument("--limit", type=int, help="Only run the first N sample cases.")
    run.add_argument("--workers", type=int, default=8)
    run.add_argument(
        "--budget",
        type=float,
        help="Stop starting new cases once the run has cost this many dollars.",
    )
    run.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    _add_repo_argument(run)
    _add_dataset_argument(run)

    report = eval_commands.add_parser("report", help="Show the scores of a run.")
    report.add_argument("name")
    report.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)

    compare = eval_commands.add_parser("compare", help="Compare two runs case by case.")
    compare.add_argument("name_a")
    compare.add_argument("name_b")
    compare.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    return parser


def _add_repo_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--repo",
        type=Path,
        default=DEFAULT_KERNEL_DIR,
        help=f"Path to the kernel clone (default: {DEFAULT_KERNEL_DIR}).",
    )


def _add_dataset_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--path",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help=f"Path to the cases file (default: {DEFAULT_DATASET_PATH}).",
    )


def main(argv: Sequence[str] | None = None) -> int:
    load_dotenv(Path(".env"))  # ANTHROPIC_API_KEY from ./.env, if the file exists.
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "kernel" and args.kernel_command == "fetch":
        return _kernel_fetch(args.repo)
    if args.command == "kernel" and args.kernel_command == "stats":
        return _kernel_stats(args.repo)
    if args.command == "dataset" and args.dataset_command == "build":
        cutoff = datetime.combine(args.cutoff, time(), tzinfo=UTC)
        return _dataset_build(args.repo, args.path, cutoff)
    if args.command == "dataset" and args.dataset_command == "show":
        return _dataset_show(args.path, args.split, args.n, args.seed)
    if args.command == "predict":
        return _predict(args.case_id, args.method, args.repo, args.path, args.save_trace)
    if args.command == "world":
        return _world(args)
    if args.command == "serve":
        module, port = SERVICES[args.service]
        import uvicorn

        uvicorn.run(
            f"reg_hunt.services.{module}:app_from_env",
            factory=True,
            host=args.host,
            port=args.port or port,
            log_level="warning",  # Each service writes its own JSON request logs.
        )
        return 0
    if args.command == "trace":
        return _show_trace(args.runs_dir / args.name, args.case_id, args.lines, args.prompt)
    if args.command == "eval" and args.eval_command == "sample":
        return _eval_sample(args.path, args.out, args.dev_size, args.seed, args.force)
    if args.command == "eval" and args.eval_command == "run":
        return _eval_run(args)
    if args.command == "eval" and args.eval_command == "report":
        print(format_report(args.name, load_results(args.runs_dir / args.name)))
        return 0
    if args.command == "eval" and args.eval_command == "compare":
        a = load_results(args.runs_dir / args.name_a)
        b = load_results(args.runs_dir / args.name_b)
        print(format_compare(args.name_a, a, args.name_b, b))
        return 0
    parser.print_help()
    return 0


def _eval_sample(dataset: Path, out: Path, dev_size: int, seed: int, force: bool) -> int:
    if out.exists() and not force:
        print(f"{out} already exists. Scores are only comparable on the same sample.")
        print("Pass --force to replace it anyway, or choose another --out.")
        return 1
    ids = make_sample(load_cases(dataset), dev_size=dev_size, seed=seed)
    save_sample(ids, out)
    print(f"Saved {len(ids)} case ids to {out}.")
    return 0


def _eval_run(args: argparse.Namespace) -> int:
    all_cases = load_cases(args.path)
    cases = all_cases if args.all_cases else load_sample(args.sample, all_cases)
    if args.split:
        cases = [case for case in cases if case.split == args.split]
    if args.limit:
        cases = cases[: args.limit]
    run_dir = args.runs_dir / args.name

    def progress(result: ScoredPrediction, done: int, total: int) -> None:
        mark = "error" if result.prediction.error else f"rank {result.rank or '-'}"
        print(f"  [{done:>4}/{total}] {result.prediction.case_id} {mark}", flush=True)

    print(f"Running {args.method} on {len(cases)} cases -> {run_dir}")
    results = run_eval(
        METHODS[args.method](),
        cases,
        args.repo,
        run_dir,
        workers=args.workers,
        on_result=progress,
        budget_usd=args.budget,
    )
    ids = {case.id for case in cases}
    print()
    scored = [r for r in results if r.prediction.case_id in ids]
    print(format_report(args.name, scored))
    total = sum(r.prediction.cost_usd for r in scored)
    print()
    print(f"Total cost: ${total:.2f} for {len(scored)} of {len(cases)} cases.")
    return 0


def _world(args: argparse.Namespace) -> int:
    folder: Path = args.world_dir
    if args.world_command == "init":
        if (folder / "state.json").exists() and not args.force:
            print(f"A world already exists in {folder}. Pass --force to start over.")
            return 1
        world = World.create(args.repo, folder, seed=args.seed)
        print(world.summary())
        return 0
    if not (folder / "state.json").exists():
        print(f"No world in {folder}. Run `reg-hunt world init` first.")
        return 1
    world = World.load(args.repo, folder)
    if args.world_command == "tick":
        for _ in range(args.n):
            for case in world.tick():
                print(f"Tick {world.state.tick}: CI caught a bug -> case {case.id}")
        print(world.summary())
    elif args.world_command == "plant":
        bug = world.plant(BugKind(args.kind) if args.kind else None)
        world.save()
        if bug is None:
            print("Found no spot for that kind of bug.")
            return 1
        print(f"Planted a {bug.kind} bug in {bug.function}() as {bug.culprit_sha[:12]}.")
        print(f"The CI will catch it after {bug.detect_after} more commits.")
    elif args.world_command == "status":
        print(world.summary())
    elif args.world_command == "log":
        for commit in world.state.commits:
            mark = {"bug": "BUG ", "distractor": "trap"}.get(commit.kind, "    ")
            print(f"{mark} {commit.sha[:12]} {commit.date:%m-%d %H:%M} {commit.subject}")
    return 0


def _show_trace(run_dir: Path, case_id: str, max_lines: int, show_prompt: bool) -> int:
    path = trace_path(run_dir, case_id)
    if not path.exists():
        print(f"No trace at {path}. Only agent runs save traces.")
        return 1
    print(format_trace(load_trace(path), max_output_lines=max_lines, show_prompt=show_prompt))
    return 0


def _predict(
    case_id: str, method_name: str, repo: Path, path: Path, trace_file: Path | None = None
) -> int:
    case = next((c for c in load_cases(path) if c.id == case_id), None)
    if case is None:
        print(f"No case with id {case_id} in {path}.")
        return 1
    method = METHODS[method_name]()
    prediction = method.predict(case, GitTools(repo=repo, base_sha=case.base_sha))
    rank = answer_rank(prediction.suspects, case.culprit_sha)

    print(f"Case {case.id} [{case.split}]: {case.fix_subject}")
    print(f"Method: {prediction.method}")
    print(f"Reasoning: {prediction.reasoning}")
    print(f"Tool calls: {prediction.tool_calls}, time: {prediction.seconds:.1f}s")
    print("Suspects:")
    for position, suspect in enumerate(prediction.suspects, start=1):
        marker = "  <-- the culprit" if position == rank else ""
        print(f"  {position:>2}. {suspect}{marker}")
    found = f"rank {rank}" if rank else "not in the suspects"
    print(f"Culprit {case.culprit_sha[:12]} ({case.culprit_subject}): {found}")
    if trace_file is not None:
        if prediction.trace is None:
            print(f"The {method_name} method keeps no trace.")
        else:
            save_trace(prediction.trace, trace_file)
            print(f"Trace saved to {trace_file}.")
    return 0


def _dataset_build(repo: Path, path: Path, cutoff: datetime) -> int:
    print("Building cases from the mlx5 history...")
    result = build_cases(repo, test_cutoff=cutoff)
    save_cases(result.cases, path)

    print(f"\nFix commits found:  {result.candidates:,}")
    for reason in DropReason:
        print(f"  dropped: {reason.value:<40} {result.funnel[reason]:>5,}")
    print(f"  kept:    {'':<40} {result.funnel['kept']:>5,}")
    splits = Counter(case.split for case in result.cases)
    print(f"\nSplit (cutoff {cutoff:%Y-%m-%d}): dev {splits['dev']:,}, test {splits['test']:,}")
    print(f"Saved to {path}")
    return 0


def _dataset_show(path: Path, split: str | None, n: int, seed: int) -> int:
    cases = [case for case in load_cases(path) if split is None or case.split == split]
    for case in random.Random(seed).sample(cases, min(n, len(cases))):
        print("=" * 80)
        print(f"Case {case.id} [{case.split}]  fix landed {case.fix_date:%Y-%m-%d}")
        print("-" * 80)
        print(case.bug_report)
        print("-" * 80)
        print(f"ANSWER: {case.culprit_sha[:12]} {case.culprit_subject}")
        print(
            f"        landed {case.culprit_date:%Y-%m-%d}, "
            f"{case.mlx5_commits_between} mlx5 commits before the fix"
        )
    return 0


def _kernel_fetch(repo: Path) -> int:
    print(f"Fetching the kernel into {repo} (the first run downloads 1-2 GB)...")
    fetch_kernel(repo)
    print("Done.")
    return 0


def _kernel_stats(repo: Path) -> int:
    try:
        commits = list(iter_commits(repo))
    except GitError as error:
        print(f"Could not read the kernel history: {error}")
        print("Run `reg-hunt kernel fetch` first.")
        return 1
    stats = history_stats(commits)
    if stats.first_date is None or stats.last_date is None:
        print("No mlx5 commits found. Run `reg-hunt kernel fetch` first.")
        return 1

    share = 100 * stats.fix_commits / stats.total_commits
    print("mlx5 driver history")
    print(f"  Commits:            {stats.total_commits:,}")
    print(f"  Commits with Fixes: {stats.fix_commits:,} ({share:.1f}%)")
    print(f"  Fixes: tags total:  {stats.fixes_tags:,}")
    print(f"  Date range:         {stats.first_date:%Y-%m-%d} to {stats.last_date:%Y-%m-%d}")
    print()
    print("Fix commits per year:")
    for year in sorted(stats.fix_commits_per_year):
        print(f"  {year}: {stats.fix_commits_per_year[year]:,}")
    print()
    print(f"Latest {SAMPLE_SIZE} fix commits:")
    for commit in [c for c in commits if c.fixes][:SAMPLE_SIZE]:
        _print_fix_sample(commit)
    return 0


def _print_fix_sample(commit: Commit) -> None:
    print(f"  {commit.sha[:12]} {commit.subject}")
    for ref in commit.fixes:
        print(f"    fixes {ref.sha_prefix} {ref.subject or ''}".rstrip())
