"""The hunter: a job queue that runs a method (usually the agent) on cases.

A hunt is one job: one method on one case. Jobs live in SQLite, so they survive a
restart. Worker threads take queued jobs one at a time.

Reliability rules:
- A crash (an exception, like a network failure) is retried, up to `max_attempts`.
- A finished answer is never retried, even a wrong one. Running it again costs money
  and gives the same kind of answer.
- A job that was running when the service stopped goes back to the queue at startup.
- A daily spending limit. Over the limit, new hunts are refused, and queued hunts are
  skipped instead of run.
"""

import json
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel

from libs.agents.prediction import Method, Prediction, answer_rank
from libs.agents.tools import GitTools
from libs.common.common import get_logger
from libs.data.dataset import Case, load_cases

log = get_logger("hunter")


class HuntStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"  # Crashed on every attempt.
    SKIPPED = "skipped"  # Not run: the daily budget was used up.


class Hunt(BaseModel):
    id: int
    case_id: str
    method: str
    status: HuntStatus
    attempts: int = 0
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    suspects: list[str] = []
    reasoning: str = ""
    rank: int | None = None  # Where the real culprit is among the suspects.
    cost_usd: float = 0.0
    tool_calls: int = 0
    seconds: float = 0.0


class BudgetExceeded(RuntimeError):
    pass


class CaseNotFound(LookupError):
    pass


class CaseSource(Protocol):
    def get(self, case_id: str) -> Case: ...


class CaseSummary(BaseModel):
    """One line of the case list. The full case, with the answer, comes from get()."""

    id: str
    split: str
    title: str
    fix_date: datetime
    mlx5_commits_between: int


class CasePage(BaseModel):
    total: int  # Cases that match the filter, before paging.
    cases: list[CaseSummary]


class DatasetCases:
    """The real bug cases from the dataset file, newest fix first. Kept in memory."""

    def __init__(self, cases: Iterable[Case]) -> None:
        ordered = sorted(cases, key=lambda case: case.fix_date, reverse=True)
        self.cases = {case.id: case for case in ordered}

    @classmethod
    def from_file(cls, path: Path) -> "DatasetCases":
        return cls(load_cases(path) if path.exists() else [])

    def get(self, case_id: str) -> Case:
        try:
            return self.cases[case_id]
        except KeyError:
            raise CaseNotFound(f"No case {case_id!r}.") from None

    def find(
        self, split: str | None = None, query: str = "", limit: int = 50, offset: int = 0
    ) -> CasePage:
        """Filter by split and by words in the report, then return one page."""
        words = query.lower().split()
        found = [
            case
            for case in self.cases.values()
            if (split is None or case.split == split)
            and all(word in f"{case.id} {case.bug_report}".lower() for word in words)
        ]
        return CasePage(
            total=len(found),
            cases=[
                CaseSummary(
                    id=case.id,
                    split=case.split,
                    title=case.bug_report.split("\n", 1)[0],
                    fix_date=case.fix_date,
                    mlx5_commits_between=case.mlx5_commits_between,
                )
                for case in found[offset : offset + limit]
            ],
        )


_COLUMNS = (
    "id, case_id, method, status, attempts, created_at, started_at, finished_at, error, "
    "suspects, reasoning, rank, cost_usd, tool_calls, seconds"
)


def _now() -> datetime:
    return datetime.now(UTC)


class HuntStore:
    """Hunts in SQLite. One connection, guarded by a lock, shared by all threads."""

    def __init__(self, path: Path) -> None:
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock, self.db:
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS hunts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id TEXT NOT NULL, method TEXT NOT NULL, status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
                    started_at TEXT, finished_at TEXT, error TEXT,
                    suspects TEXT NOT NULL DEFAULT '[]', reasoning TEXT NOT NULL DEFAULT '',
                    rank INTEGER, cost_usd REAL NOT NULL DEFAULT 0,
                    tool_calls INTEGER NOT NULL DEFAULT 0, seconds REAL NOT NULL DEFAULT 0,
                    trace TEXT)"""
            )

    def _row(self, row: tuple[Any, ...]) -> Hunt:
        values = dict(zip([c.strip() for c in _COLUMNS.split(",")], row, strict=True))
        values["suspects"] = json.loads(values["suspects"])
        return Hunt.model_validate(values)

    def add(self, case_id: str, method: str) -> Hunt:
        with self.lock, self.db:
            cursor = self.db.execute(
                "INSERT INTO hunts (case_id, method, status, created_at) VALUES (?, ?, ?, ?)",
                (case_id, method, HuntStatus.QUEUED, _now().isoformat()),
            )
            hunt_id = cursor.lastrowid
        assert hunt_id is not None
        return self.get(hunt_id)

    def get(self, hunt_id: int) -> Hunt:
        with self.lock:
            row = self.db.execute(
                f"SELECT {_COLUMNS} FROM hunts WHERE id = ?", (hunt_id,)
            ).fetchone()
        if row is None:
            raise KeyError(hunt_id)
        return self._row(row)

    def list(self, limit: int = 100) -> list[Hunt]:
        with self.lock:
            rows = self.db.execute(
                f"SELECT {_COLUMNS} FROM hunts ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row(row) for row in rows]

    def trace(self, hunt_id: int) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute("SELECT trace FROM hunts WHERE id = ?", (hunt_id,)).fetchone()
        if row is None:
            raise KeyError(hunt_id)
        return json.loads(row[0]) if row[0] else None

    def has_hunt(self, case_id: str, method: str) -> bool:
        """True if this case already has a hunt by this method that did not fail."""
        with self.lock:
            row = self.db.execute(
                "SELECT 1 FROM hunts WHERE case_id = ? AND method = ? AND status != ?",
                (case_id, method, HuntStatus.FAILED),
            ).fetchone()
        return row is not None

    def claim_next(self) -> Hunt | None:
        """Mark the oldest queued hunt as running and return it. Safe across threads."""
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT id FROM hunts WHERE status = ? ORDER BY id LIMIT 1", (HuntStatus.QUEUED,)
            ).fetchone()
            if row is None:
                return None
            self.db.execute(
                "UPDATE hunts SET status = ?, attempts = attempts + 1, started_at = ? WHERE id = ?",
                (HuntStatus.RUNNING, _now().isoformat(), row[0]),
            )
        return self.get(row[0])

    def finish(self, hunt_id: int, prediction: Prediction, rank: int | None) -> None:
        trace = prediction.trace.model_dump_json() if prediction.trace else None
        with self.lock, self.db:
            self.db.execute(
                "UPDATE hunts SET status = ?, finished_at = ?, error = ?, suspects = ?, "
                "reasoning = ?, rank = ?, cost_usd = cost_usd + ?, tool_calls = ?, "
                "seconds = ?, trace = ? WHERE id = ?",
                (
                    HuntStatus.DONE,
                    _now().isoformat(),
                    prediction.error,
                    json.dumps(prediction.suspects),
                    prediction.reasoning,
                    rank,
                    prediction.cost_usd,
                    prediction.tool_calls,
                    prediction.seconds,
                    trace,
                    hunt_id,
                ),
            )

    def end(self, hunt_id: int, status: HuntStatus, error: str) -> None:
        """End a hunt without an answer: failed, skipped, or back to the queue."""
        finished = None if status is HuntStatus.QUEUED else _now().isoformat()
        with self.lock, self.db:
            self.db.execute(
                "UPDATE hunts SET status = ?, error = ?, finished_at = ? WHERE id = ?",
                (status, error, finished, hunt_id),
            )

    def requeue_running(self) -> int:
        """At startup: hunts left running by a stopped service go back to the queue."""
        with self.lock, self.db:
            cursor = self.db.execute(
                "UPDATE hunts SET status = ? WHERE status = ?",
                (HuntStatus.QUEUED, HuntStatus.RUNNING),
            )
        return cursor.rowcount

    def spent_since(self, moment: datetime) -> float:
        with self.lock:
            row = self.db.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) FROM hunts WHERE finished_at >= ?",
                (moment.isoformat(),),
            ).fetchone()
        return float(row[0])

    def counts(self) -> dict[str, int]:
        with self.lock:
            rows = self.db.execute("SELECT status, COUNT(*) FROM hunts GROUP BY status").fetchall()
        return {status: count for status, count in rows}


class Hunter:
    def __init__(
        self,
        store: HuntStore,
        cases: CaseSource,
        methods: dict[str, Callable[[], Method]],
        repo: Path,
        daily_budget_usd: float = 1.00,
        max_attempts: int = 2,
        workers: int = 1,
    ) -> None:
        self.store = store
        self.cases = cases
        self.methods = methods
        self.repo = repo
        self.daily_budget_usd = daily_budget_usd
        self.max_attempts = max_attempts
        self.workers = workers
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    # -- The budget -------------------------------------------------------------------

    def spent_today(self) -> float:
        midnight = _now().replace(hour=0, minute=0, second=0, microsecond=0)
        return self.store.spent_since(midnight)

    def budget_left(self) -> float:
        return max(0.0, self.daily_budget_usd - self.spent_today())

    def _is_free(self, method: str) -> bool:
        """A local model costs nothing, so the daily budget does not stop it."""
        factory = self.methods.get(method)
        return factory is not None and bool(getattr(factory(), "free", False))

    # -- Adding hunts -----------------------------------------------------------------

    def submit(self, case_id: str, method: str) -> Hunt:
        if method not in self.methods:
            raise KeyError(f"Unknown method {method!r}.")
        if self.budget_left() <= 0 and not self._is_free(method):
            raise BudgetExceeded(
                f"Today's budget of ${self.daily_budget_usd:.2f} is used up. "
                "Raise HUNT_DAILY_BUDGET_USD or wait until tomorrow (UTC)."
            )
        self.cases.get(case_id)  # Fails early if the case does not exist.
        hunt = self.store.add(case_id, method)
        log.info("queued", extra={"fields": {"hunt": hunt.id, "case": case_id, "method": method}})
        return hunt

    # -- Running hunts ----------------------------------------------------------------

    def run_one(self) -> Hunt | None:
        """Run the oldest queued hunt. Returns it when done, or None if the queue is empty."""
        hunt = self.store.claim_next()
        if hunt is None:
            return None
        if self.budget_left() <= 0 and not self._is_free(hunt.method):
            self.store.end(hunt.id, HuntStatus.SKIPPED, "The daily budget was used up.")
            return self.store.get(hunt.id)
        try:
            case = self.cases.get(hunt.case_id)
            method = self.methods[hunt.method]()
            prediction = method.predict(case, GitTools(self.repo, case.base_sha))
        except Exception as error:  # A crash, like a network error. Retry it.
            message = f"{type(error).__name__}: {error}"
            retry = hunt.attempts < self.max_attempts
            status = HuntStatus.QUEUED if retry else HuntStatus.FAILED
            self.store.end(hunt.id, status, message)
            log.warning(
                "hunt crashed",
                extra={"fields": {"hunt": hunt.id, "attempt": hunt.attempts, "retry": retry}},
            )
            return self.store.get(hunt.id)
        rank = answer_rank(prediction.suspects, case.culprit_sha)
        self.store.finish(hunt.id, prediction, rank)
        log.info(
            "hunt done",
            extra={
                "fields": {
                    "hunt": hunt.id,
                    "case": case.id,
                    "rank": rank,
                    "cost_usd": round(prediction.cost_usd, 4),
                }
            },
        )
        return self.store.get(hunt.id)

    def start(self) -> None:
        requeued = self.store.requeue_running()
        if requeued:
            log.info("requeued hunts left running", extra={"fields": {"count": requeued}})
        self._stop.clear()
        for number in range(self.workers):
            thread = threading.Thread(target=self._loop, name=f"hunter-{number}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=5)
        self._threads.clear()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if self.run_one() is None:
                    self._stop.wait(0.5)  # Queue empty: check again soon.
            except Exception:  # Never let one bad job kill the worker.
                log.exception("worker error")
                time.sleep(1)
