"""reg-hunt predict: run one method on one case, and show its suspects next to the answer."""

from argparse import Namespace

from libs.agents.methods import METHODS
from libs.agents.prediction import answer_rank
from libs.agents.tools import GitTools
from libs.agents.trace import save_trace
from libs.data.dataset import load_cases


def run(args: Namespace) -> int:
    case = next((c for c in load_cases(args.path) if c.id == args.case_id), None)
    if case is None:
        print(f"No case with id {args.case_id} in {args.path}.")
        return 1
    method = METHODS[args.method]()
    prediction = method.predict(case, GitTools(repo=args.repo, base_sha=case.base_sha))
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
    if args.save_trace is not None:
        if prediction.trace is None:
            print(f"The {args.method} method keeps no trace.")
        else:
            save_trace(prediction.trace, args.save_trace)
            print(f"Trace saved to {args.save_trace}.")
    return 0
