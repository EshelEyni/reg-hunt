"""Search over past bugs: the "R" in RAG (retrieval-augmented generation).

Each past mlx5 fix is one document: its report, plus the commit that caused it. When
the agent works on a new bug, it can ask: "which past bugs look like this one?" Past
bugs in the same code often point to the same kinds of mistakes and the same files.

Ranking uses BM25, a classic keyword-ranking formula. A document scores high when it
shares rare words with the query, many times, and is not overly long. BM25 needs no
model and no API calls, so it is free and fast, and it runs on a small server.

The time fence matters here too. A search for a case only returns bugs fixed before
that case's starting point. Otherwise, the agent could find the answer in the index.
"""

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime
from functools import cache
from pathlib import Path

from pydantic import BaseModel

from libs.data.dataset import Case, load_cases

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")

# Words that appear in almost every mlx5 report and carry no signal.
_STOP = {
    "the", "and", "for", "that", "this", "with", "when", "from", "are", "not", "was",
    "which", "but", "can", "has", "have", "will", "its", "should", "into", "than",
    "also", "been", "only", "net", "mlx5", "mlx5e", "commit",
}  # fmt: skip


def tokenize(text: str) -> list[str]:
    """Lowercase words. A code name also adds its parts: mlx5e_rx_poll -> mlx5e, rx, poll."""
    tokens = []
    for word in _WORD.findall(text):
        word = word.lower()
        if word not in _STOP:
            tokens.append(word)
        if "_" in word:
            tokens += [p for p in word.split("_") if len(p) >= 3 and p not in _STOP]
    return tokens


class PastBug(BaseModel):
    id: str  # The fix's case id.
    date: datetime  # When the fix landed.
    title: str  # The fix's subject.
    report: str
    culprit_sha: str
    culprit_subject: str


class Hit(BaseModel):
    bug: PastBug
    score: float


def past_bugs(cases: Iterable[Case]) -> list[PastBug]:
    """Turn dataset cases into searchable past bugs."""
    return [
        PastBug(
            id=case.id,
            date=case.fix_date,
            title=case.fix_subject,
            report=case.bug_report,
            culprit_sha=case.culprit_sha,
            culprit_subject=case.culprit_subject,
        )
        for case in cases
    ]


class BugIndex:
    """A BM25 index over past bugs."""

    def __init__(self, bugs: Sequence[PastBug], k1: float = 1.5, b: float = 0.75) -> None:
        self.bugs = list(bugs)
        self.k1 = k1
        self.b = b
        self.lengths: list[int] = []
        # term -> [(bug index, count of the term in that bug)]
        self.postings: dict[str, list[tuple[int, int]]] = {}
        for index, bug in enumerate(self.bugs):
            counts = Counter(tokenize(f"{bug.title}\n{bug.report}\n{bug.culprit_subject}"))
            self.lengths.append(sum(counts.values()))
            for term, count in counts.items():
                self.postings.setdefault(term, []).append((index, count))
        self.average_length = sum(self.lengths) / len(self.lengths) if self.lengths else 0.0

    def search(
        self,
        query: str,
        k: int = 5,
        before: datetime | None = None,
        exclude: Iterable[str] = (),
    ) -> list[Hit]:
        """The k best matches. Only bugs fixed before `before`, never those in `exclude`."""
        skip = set(exclude)
        n = len(self.bugs)
        scores: defaultdict[int, float] = defaultdict(float)
        for term in set(tokenize(query)):
            postings = self.postings.get(term, [])
            if not postings:
                continue
            # Rare terms weigh more (inverse document frequency).
            idf = math.log(1 + (n - len(postings) + 0.5) / (len(postings) + 0.5))
            for index, count in postings:
                norm = 1 - self.b + self.b * self.lengths[index] / self.average_length
                scores[index] += idf * count * (self.k1 + 1) / (count + self.k1 * norm)
        hits = []
        for index, score in sorted(scores.items(), key=lambda item: -item[1]):
            bug = self.bugs[index]
            if bug.id in skip or (before is not None and bug.date >= before):
                continue
            hits.append(Hit(bug=bug, score=round(score, 3)))
            if len(hits) == k:
                break
        return hits


def format_hits(hits: Sequence[Hit], report_chars: int = 400) -> str:
    """Search results as text for the agent."""
    if not hits:
        return "No similar past bugs found."
    blocks = []
    for hit in hits:
        bug = hit.bug
        report = bug.report.strip()
        if len(report) > report_chars:
            report = report[:report_chars] + "..."
        blocks.append(
            f"Past bug fixed {bug.date:%Y-%m-%d} (score {hit.score:.1f}): {bug.title}\n"
            f"Caused by {bug.culprit_sha[:12]} {bug.culprit_subject}\n"
            f"Report: {report}"
        )
    return "\n\n".join(blocks)


class PastBugsSearch:
    """The past-bugs search for the agent, run in this process from the cases file."""

    def __init__(self, dataset: Path, k: int = 5) -> None:
        self.dataset = dataset
        self.k = k

    def __call__(self, query: str, case: Case) -> str:
        """Past bugs like the query, fixed before the case's starting point, as text."""
        hits = _index(self.dataset).search(query, self.k, before=case.fix_date, exclude=[case.id])
        return format_hits(hits)


@cache
def _index(dataset: Path) -> BugIndex:
    """Build the index once per cases file. Every hunt and eval case then reuses it."""
    return BugIndex(past_bugs(load_cases(dataset)))
