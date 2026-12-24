"""Issues taken back in time, and the order in which things happened."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import issue, reply

from dejafix.tickets import as_of, known_before, link_as_of, maintainer_replies, ticket_text, timeline

Pool = dict[int, dict[str, Any]]


def test_an_issue_is_shown_as_it_read_then(pool: Pool) -> None:
    text = ticket_text(as_of(pool[1], "2025-05-31T00:00:00Z"))
    assert "spaces breaks [2025-01-01]" in text and "It is about spaces [2025-01-01]" in text
    later = ticket_text(as_of(pool[1], "2025-06-01T00:00:00Z"))
    assert "quote paths with spaces [2025-06-01]" in later and "[2025-06-02]" not in later


def test_an_issue_without_its_history_is_refused(pool: Pool) -> None:
    del pool[1]["history"]
    with pytest.raises(KeyError, match="--history"):
        as_of(pool[1], "2025-05-31T00:00:00Z")


def test_only_maintainers_replies_written_by_then(pool: Pool) -> None:
    assert maintainer_replies(pool[1], "2025-02-28T00:00:00Z") == []
    assert maintainer_replies(pool[1], "2025-04-01T00:00:00Z") == ["quote the path [2025-03-01]"]
    assert len(maintainer_replies(pool[1], until=None)) == 2


def test_a_loose_pointer_is_a_duplicate_link_only_once_the_issue_is_closed_as_one() -> None:
    open_issue = issue(2, "2025-02-01", "x", [reply("2025-02-02", "see #1")])
    assert link_as_of(open_issue, "2025-12-01T00:00:00Z") is None
    closed = issue(2, "2025-02-01", "x", [reply("2025-02-02", "see #1")], closed="2025-02-04")
    assert link_as_of(closed, "2025-02-03T00:00:00Z") is None
    assert link_as_of(closed, "2025-02-05T00:00:00Z") == 1
    said = issue(2, "2025-02-01", "x", [reply("2025-02-02", "is this a duplicate of #1?")])
    assert link_as_of(said, "2025-02-03T00:00:00Z") == 1


def test_a_user_cannot_make_a_link() -> None:
    said = issue(2, "2025-02-01", "x", [reply("2025-02-02", "duplicate of #1", who="NONE")])
    assert link_as_of(said, "2025-12-01T00:00:00Z") is None


def test_events_come_in_the_order_they_happened(pool: Pool) -> None:
    events = [(e.at[:10], e.kind, e.number) for e in timeline(list(pool), pool)]
    assert events == [
        ("2025-01-01", "opened", 1),
        ("2025-02-01", "opened", 2),
        ("2025-02-02", "replied", 2),
        ("2025-02-05", "opened", 3),
        ("2025-02-06", "replied", 3),
        ("2025-02-10", "opened", 4),
        ("2025-02-11", "replied", 4),
        ("2025-03-01", "replied", 1),
        ("2025-04-01", "opened", 5),
        ("2025-04-02", "replied", 5),
        ("2025-05-01", "replied", 1),
        ("2025-05-10", "opened", 6),
        ("2025-05-11", "replied", 6),
    ]


def test_replies_nobody_reads_between_are_one_event(pool: Pool) -> None:
    events = [(e.at[:10], e.kind, e.number) for e in timeline([1, 6], pool)]
    assert events == [
        ("2025-01-01", "opened", 1),
        ("2025-05-01", "replied", 1),
        ("2025-05-10", "opened", 6),
        ("2025-05-11", "replied", 6),
    ]


def test_after_the_last_issue_only_first_answers_are_kept(pool: Pool) -> None:
    events = [(e.at[:10], e.kind, e.number) for e in timeline([1, 5], pool)]
    assert events[-1] == ("2025-04-02", "replied", 5)  # and not #1's second answer of 2025-05-01
    assert [e.number for e in timeline([1], pool)] == [1, 1]


def test_what_memory_could_hold_when_a_repeat_was_opened(pool: Pool, stream: list[dict[str, Any]]) -> None:
    held = {t["number"]: known_before(t, stream, pool) for t in stream if t["role"] == "repeat"}
    assert held == {2: "nothing", 4: "link", 5: "answer", 6: "answer"}
