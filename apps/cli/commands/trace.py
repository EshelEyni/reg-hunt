"""reg-hunt trace: show how the agent worked on one case of a saved run, turn by turn."""

from argparse import Namespace

from libs.agents.trace import format_trace, load_trace, trace_path


def show(args: Namespace) -> int:
    path = trace_path(args.runs_dir / args.name, args.case_id)
    if not path.exists():
        print(f"No trace at {path}. Only agent runs save traces.")
        return 1
    print(format_trace(load_trace(path), max_output_lines=args.lines, show_prompt=args.prompt))
    return 0
