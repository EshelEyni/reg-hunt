"""The world's state and its clock.

Each tick, the team makes a few commits. Most are harmless. Some plant a bug. Then
the nightly CI runs. It catches each bug a few commits after it landed, and each
catch becomes a bug report and a case.

All commits go on one branch in the kernel clone, on top of the real history. So the
agent searches the real mlx5 history plus the world's new commits. The state is saved
as JSON, so the world can stop and continue later. Ticks use a fixed seed, so the same
seed gives the same world.
"""

import random
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, Field

from reg_hunt.dataset import Case
from reg_hunt.git import run_git
from reg_hunt.kernel import KERNEL_BRANCH
from reg_hunt.world.ci import TESTS, bug_report, failure_log
from reg_hunt.world.commits import commit_file, list_files, read_file
from reg_hunt.world.mutations import Bug, BugKind, Change, make_noise, plant_bug
from reg_hunt.world.people import QA, owner

DEFAULT_WORLD_DIR = Path("data/world")
BRANCH = "reg-hunt-world"
CORE = "drivers/net/ethernet/mellanox/mlx5/core"


class WorldCommit(BaseModel):
    sha: str
    tick: int
    kind: str  # "noise", "bug", or "distractor" (noise on top of a bug's function)
    author: str
    subject: str
    path: str
    function: str
    date: datetime


class PlantedBug(BaseModel):
    culprit_sha: str
    kind: BugKind
    path: str
    function: str
    line: int
    subject: str
    date: datetime
    detect_after: int  # The CI catches it once this many newer commits exist.
    commits_since: int = 0
    case_id: str | None = None  # Set when the CI catches it.


class CiRun(BaseModel):
    number: int
    tick: int
    head: str
    date: datetime
    failed_tests: list[str] = Field(default_factory=list)


class WorldState(BaseModel):
    seed: int
    root_sha: str  # The real kernel commit the world started from.
    head: str
    clock: datetime
    tick: int = 0
    bug_rate: float = 0.2  # The share of commits that plant a bug.
    commits: list[WorldCommit] = Field(default_factory=list)
    bugs: list[PlantedBug] = Field(default_factory=list)
    runs: list[CiRun] = Field(default_factory=list)
    cases: list[Case] = Field(default_factory=list)
    # Reports an engineer typed in by hand. Their answer is unknown, so they are not scored.
    reports: list[Case] = Field(default_factory=list)


class World:
    def __init__(self, repo: Path, state: WorldState, folder: Path = DEFAULT_WORLD_DIR) -> None:
        self.repo = repo
        self.state = state
        self.folder = folder
        self._files: list[str] | None = None  # The world edits files but never adds any.

    # -- Saving and loading -----------------------------------------------------------

    @classmethod
    def create(
        cls, repo: Path, folder: Path = DEFAULT_WORLD_DIR, seed: int = 1, start: str | None = None
    ) -> "World":
        """Start a new world on top of a real kernel commit (default: the newest one)."""
        root = run_git(repo, "rev-parse", start or KERNEL_BRANCH).strip()
        date = datetime.fromisoformat(run_git(repo, "log", "-1", "--format=%cI", root).strip())
        state = WorldState(seed=seed, root_sha=root, head=root, clock=date)
        world = cls(repo, state, folder)
        world._move_branch()
        world.save()
        return world

    @classmethod
    def load(cls, repo: Path, folder: Path = DEFAULT_WORLD_DIR) -> "World":
        path = folder / "state.json"
        state = WorldState.model_validate_json(path.read_text(encoding="utf-8"))
        return cls(repo, state, folder)

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "state.json").write_text(
            self.state.model_dump_json(indent=2), encoding="utf-8"
        )
        cases = "".join(case.model_dump_json() + "\n" for case in self.state.cases)
        (self.folder / "cases.jsonl").write_text(cases, encoding="utf-8")

    @property
    def cases_path(self) -> Path:
        return self.folder / "cases.jsonl"

    # -- The clock --------------------------------------------------------------------

    def tick(self) -> list[Case]:
        """One day in the world: a few commits, then a CI run. Returns the new cases."""
        self.state.tick += 1
        rng = random.Random(f"{self.state.seed}-{self.state.tick}")
        for _ in range(rng.randint(1, 4)):
            if rng.random() < self.state.bug_rate:
                bug = self.plant(rng=rng)
                if bug is not None and rng.random() < 0.5:
                    self._noise(rng, path=bug.path, function=bug.function)
            else:
                self._noise(rng)
        cases = self.run_ci(rng)
        self.save()
        return cases

    def plant(
        self, kind: BugKind | None = None, rng: random.Random | None = None
    ) -> PlantedBug | None:
        """Plant one bug now. With `kind`, only that kind of bug."""
        rng = rng or random.Random(
            f"{self.state.seed}-{self.state.tick}-plant-{len(self.state.bugs)}"
        )
        for path in self._shuffled_files(rng):
            bug = plant_bug(path, read_file(self.repo, self.state.head, path), rng, kind)
            if bug is not None:
                return self._land_bug(bug, rng)
        return None

    def run_ci(self, rng: random.Random) -> list[Case]:
        """The nightly CI run. Catches each bug that is old enough. Returns new cases."""
        run = CiRun(
            number=len(self.state.runs) + 1,
            tick=self.state.tick,
            head=self.state.head,
            date=self.state.clock,
        )
        self.state.runs.append(run)
        new_cases = []
        for bug in self.state.bugs:
            if bug.case_id is not None or bug.commits_since < bug.detect_after:
                continue
            test = rng.choice(TESTS[bug.kind])
            run.failed_tests.append(test)
            new_cases.append(self._file_report(bug, test, run, rng))
        return new_cases

    # -- Inside -----------------------------------------------------------------------

    def _shuffled_files(self, rng: random.Random) -> list[str]:
        if self._files is None:
            self._files = [
                f for f in list_files(self.repo, self.state.head, CORE) if f.endswith(".c")
            ]
        files = list(self._files)
        rng.shuffle(files)
        return files

    def _noise(
        self, rng: random.Random, path: str | None = None, function: str | None = None
    ) -> None:
        paths = [path] if path else self._shuffled_files(rng)[:20]
        for candidate in paths:
            change = make_noise(
                candidate, read_file(self.repo, self.state.head, candidate), rng, function
            )
            if change is not None:
                self._commit(change, "distractor" if function else "noise", rng)
                return

    def _land_bug(self, bug: Bug, rng: random.Random) -> PlantedBug:
        commit = self._commit(bug.change, "bug", rng)
        planted = PlantedBug(
            culprit_sha=commit.sha,
            kind=bug.kind,
            path=bug.change.path,
            function=bug.change.function,
            line=bug.change.line,
            subject=bug.change.subject,
            date=commit.date,
            detect_after=rng.randint(2, 10),
        )
        self.state.bugs.append(planted)
        return planted

    def _commit(self, change: Change, kind: str, rng: random.Random) -> WorldCommit:
        author = owner(change.path, rng.randrange(100))
        self.state.clock += timedelta(minutes=rng.randint(30, 8 * 60))
        message = f"{change.subject}\n\n{change.body}\n\nSigned-off-by: {author.person.signature}\n"
        sha = commit_file(
            self.repo,
            self.state.head,
            change.path,
            change.content,
            message,
            author.person,
            self.state.clock,
        )
        commit = WorldCommit(
            sha=sha,
            tick=self.state.tick,
            kind=kind,
            author=author.person.name,
            subject=change.subject,
            path=change.path,
            function=change.function,
            date=self.state.clock,
        )
        for bug in self.state.bugs:
            bug.commits_since += 1
        self.state.head = sha
        self.state.commits.append(commit)
        self._move_branch()
        return commit

    def _move_branch(self) -> None:
        run_git(self.repo, "update-ref", f"refs/heads/{BRANCH}", self.state.head)

    def _file_report(self, bug: PlantedBug, test: str, run: CiRun, rng: random.Random) -> Case:
        planted = Bug(bug.kind, _stub_change(bug))
        log = failure_log(planted, rng)
        report = bug_report(planted, test, run.number, log, rng)
        case = Case(
            id=f"world-{len(self.state.cases) + 1:03d}",
            split="world",
            bug_report=report,
            base_sha=run.head,
            fix_sha=run.head,  # Not fixed yet. The agent sees the code as of the CI run.
            fix_subject=f"{report.splitlines()[0]} (reported by {QA.person.name})",
            fix_date=run.date,
            culprit_sha=bug.culprit_sha,
            culprit_subject=bug.subject,
            culprit_date=bug.date,
            mlx5_commits_between=bug.commits_since,
        )
        bug.case_id = case.id
        self.state.cases.append(case)
        return case

    def file_report(self, title: str, text: str) -> Case:
        """An engineer files a report by hand. The agent can hunt it. No one knows the answer."""
        case = Case(
            id=f"report-{len(self.state.reports) + 1:03d}",
            split="world",
            bug_report=f"{title.strip()}\n\n{text.strip()}\n",
            base_sha=self.state.head,
            fix_sha=self.state.head,
            fix_subject=title.strip(),
            fix_date=self.state.clock,
            culprit_sha="",  # Unknown.
            culprit_subject="(unknown: filed by hand)",
            culprit_date=self.state.clock,
            mlx5_commits_between=0,
        )
        self.state.reports.append(case)
        self.save()
        return case

    def find_case(self, case_id: str) -> Case | None:
        for case in [*self.state.cases, *self.state.reports]:
            if case.id == case_id:
                return case
        return None

    def summary(self) -> str:
        state = self.state
        caught = sum(bug.case_id is not None for bug in state.bugs)
        kinds = {kind: sum(b.kind is kind for b in state.bugs) for kind in BugKind}
        lines = [
            f"Tick {state.tick}, clock {state.clock:%Y-%m-%d %H:%M}, head {state.head[:12]}",
            f"Started from {state.root_sha[:12]}. Branch: {BRANCH}",
            f"Commits: {len(state.commits)} ({sum(c.kind == 'bug' for c in state.commits)} bugs)",
            f"Bugs planted: {len(state.bugs)}, caught by CI: {caught}, still hidden: "
            f"{len(state.bugs) - caught}",
            "By kind: " + ", ".join(f"{kind} {count}" for kind, count in kinds.items()),
            f"CI runs: {len(state.runs)}, failed: {sum(bool(r.failed_tests) for r in state.runs)}",
            f"Cases: {len(state.cases)} in {self.cases_path}",
        ]
        return "\n".join(lines)


def _stub_change(bug: PlantedBug) -> Change:
    """Enough of a Change to write the log and the report, which only need the place."""
    return Change(bug.path, bug.function, bug.line, (), (), "", bug.subject, "")
