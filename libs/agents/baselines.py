"""Two non-AI baselines. Any real method has to beat them.

RecencyBaseline guesses the latest commits. It is the floor: a method that loses to it
is broken.

KeywordBaseline does what an engineer might do first. It pulls code names out of the
bug report (`sq->channel->netdev`, `mlx5e_ptp_alloc_txqsq()`, `MLX5_MAX_PORTS`) and asks
git which commits added or removed them. A commit that matches a rare name counts for
more than one that matches a common name.
"""

import re
import time
from collections import defaultdict
from dataclasses import dataclass

from libs.agents.prediction import Prediction, parse_log
from libs.agents.tools import GitTools
from libs.data.dataset import Case

TOP_K = 10

# Member access chains: sq->channel->netdev
_CHAIN_RE = re.compile(r"\b[A-Za-z_]\w*(?:->[A-Za-z_]\w*)+")
# Function calls written with parentheses: mlx5e_ptp_alloc_txqsq()
_CALL_RE = re.compile(r"\b([A-Za-z_]\w*)\(\)")
# Names with an underscore: mlx5_eswitch_block_mode, MLX5_MAX_PORTS
_SNAKE_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]*[A-Za-z0-9]\b")


def extract_identifiers(report: str, limit: int = 6) -> list[str]:
    """Pick the code names in a bug report most likely to point at the buggy code.

    Chains come first, then function calls, then other names. Longer names come first
    within each group, because they tend to be more specific.
    """
    groups = [
        _CHAIN_RE.findall(report),
        _CALL_RE.findall(report),
        _SNAKE_RE.findall(report),
    ]
    picked: list[str] = []
    for group in groups:
        for name in sorted(set(group), key=lambda n: (-len(n), n)):
            if name not in picked and len(name) >= 6:
                picked.append(name)
    return picked[:limit]


@dataclass
class RecencyBaseline:
    name: str = "recency"

    def predict(self, case: Case, tools: GitTools) -> Prediction:
        start = time.perf_counter()
        output = tools.git_log(max_count=TOP_K)
        return Prediction(
            case_id=case.id,
            method=self.name,
            suspects=parse_log(output),
            reasoning="The latest mlx5 commits before the fix.",
            tool_calls=1,
            seconds=time.perf_counter() - start,
        )


@dataclass
class KeywordBaseline:
    name: str = "keyword"
    max_matches: int = 100

    def predict(self, case: Case, tools: GitTools) -> Prediction:
        start = time.perf_counter()
        identifiers = extract_identifiers(case.bug_report)
        scores: dict[str, float] = defaultdict(float)
        dates: dict[str, str] = {}
        calls = 0
        notes = []
        for name in identifiers:
            output = tools.git_log(code_change=name, max_count=self.max_matches)
            calls += 1
            if output == "No commits match.":
                notes.append(f"{name}: 0 commits")
                continue
            lines = output.splitlines()
            notes.append(f"{name}: {len(lines)} commits")
            for line in lines:
                sha, date, _ = line.split(" ", 2)
                scores[sha] += 1 / len(lines)  # Rare names weigh more.
                dates[sha] = date

        # Highest score first. Among equal scores, the newest commit first.
        # (Python's sort is stable, so sorting by date and then by score does both.)
        ranked = sorted(scores, key=lambda sha: dates[sha], reverse=True)
        ranked.sort(key=lambda sha: scores[sha], reverse=True)
        suspects = ranked[:TOP_K]
        if len(suspects) < TOP_K:
            # Not enough matches: fill up with the latest commits.
            calls += 1
            recent = parse_log(tools.git_log(max_count=TOP_K))
            suspects += [sha for sha in recent if sha not in suspects]
            suspects = suspects[:TOP_K]

        return Prediction(
            case_id=case.id,
            method=self.name,
            suspects=suspects,
            reasoning="; ".join(notes) or "No code names found in the report.",
            tool_calls=calls,
            seconds=time.perf_counter() - start,
        )
