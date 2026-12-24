"""Tests for the past-bugs search (BM25)."""

from datetime import UTC, datetime
from pathlib import Path

from libs.data.dataset import save_cases
from libs.evals.tests.test_evaluation import _case
from libs.knowledge.search import BugIndex, PastBug, PastBugsSearch, format_hits, tokenize


def _bug(bug_id: str, title: str, report: str, day: int) -> PastBug:
    return PastBug(
        id=bug_id,
        date=datetime(2025, 1, day, tzinfo=UTC),
        title=title,
        report=report,
        culprit_sha=bug_id * 8,
        culprit_subject=f"culprit of {bug_id}",
    )


BUGS = [
    _bug("aaaaa", "Fix RX ring overflow", "mlx5e_rx_poll reads past the ring end.", 1),
    _bug("bbbbb", "Fix eswitch leak", "esw_acl_setup leaks the flow group on error.", 2),
    _bug("ccccc", "Fix RX page leak", "mlx5e_rx_alloc_page leaks a page when DMA fails.", 3),
    _bug("ddddd", "Fix health crash", "health poll crashes on a firmware reset.", 4),
]


def test_tokenize_splits_code_names() -> None:
    tokens = tokenize("The mlx5e_rx_poll() fails.")
    assert "mlx5e_rx_poll" in tokens and "poll" in tokens and "fails" in tokens
    assert "the" not in tokens and "mlx5e" not in tokens  # Stop words.


def test_search_ranks_by_shared_rare_words() -> None:
    index = BugIndex(BUGS)
    hits = index.search("eswitch flow group leak")
    assert hits[0].bug.id == "bbbbb"
    assert [hit.bug.id for hit in index.search("rx ring overflow in mlx5e_rx_poll")][:1] == [
        "aaaaa"
    ]
    assert index.search("nothing matches zzzz") == []


def test_search_respects_the_time_fence_and_exclusions() -> None:
    index = BugIndex(BUGS)
    before = datetime(2025, 1, 3, tzinfo=UTC)  # Only bugs fixed on days 1 and 2.
    ids = {hit.bug.id for hit in index.search("rx leak page", k=10, before=before)}
    assert ids <= {"aaaaa", "bbbbb"} and "ccccc" not in ids
    ids = {hit.bug.id for hit in index.search("rx leak page", k=10, exclude=["ccccc"])}
    assert "ccccc" not in ids


def test_format_hits() -> None:
    hits = BugIndex(BUGS).search("health firmware reset")
    text = format_hits(hits, report_chars=10)
    assert "Fix health crash" in text and "Caused by ddddddddddd" in text
    assert "health pol..." in text
    assert format_hits([]) == "No similar past bugs found."


def test_past_bugs_search_reads_the_cases_file(tmp_path: Path) -> None:
    old = _case("old0000000aa", bug_report="eswitch leak on unload").model_copy(
        update={"fix_date": datetime(2024, 1, 1, tzinfo=UTC)}
    )
    new = _case("new0000000bb", bug_report="eswitch leak on reload").model_copy(
        update={"fix_date": datetime(2025, 1, 1, tzinfo=UTC)}
    )
    path = tmp_path / "cases.jsonl"
    save_cases([old, new], path)
    search = PastBugsSearch(path)
    # The time fence: hunting "new", the agent sees "old", fixed earlier.
    assert "eswitch leak on unload" in search("eswitch leak", new)
    # Hunting "old", it sees neither: "new" came later, and "old" is the case itself.
    assert search("eswitch leak", old) == "No similar past bugs found."
