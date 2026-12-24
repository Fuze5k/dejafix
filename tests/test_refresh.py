"""Bringing learnings up to date with GitHub, and keeping that out of the replay."""

from __future__ import annotations

import json
import sys
from typing import Any

import pytest
from conftest import FakeAgents, FakeMeko, issue, reply

from dejafix import refresh, replay
from dejafix.judge import load_records
from dejafix.learnings_pack import learning_documents
from dejafix.memory import CollectiveMemory, Learning, learning_text, newest_learnings, saved_learnings
from dejafix.numbers import RESULTS

COMPLETED = {"state": "CLOSED", "stateReason": "COMPLETED"}
PULL = {
    "number": 9,
    "title": "Quote paths",
    "body": "Paths are quoted now.",
    "mergedAt": "2025-06-01T00:00:00Z",
}


def now(**fields: Any) -> dict[str, Any]:
    return (
        issue(1, "2025-01-01", "spaces", [reply("2025-03-01", "not supported")])
        | {"closed_by": None}
        | fields
    )


def learned(day: str, how: str = "answered") -> Learning:
    return Learning("m", learning_text(1, 1, "spaces: not supported", day, how), "2026-01-01T00:00:00Z")


def test_a_learning_is_out_of_date_once_the_issue_is_completed_or_answered_again() -> None:
    done = COMPLETED | {"closedAt": "2025-06-01T00:00:00Z", "closed_by": PULL}
    assert refresh.out_of_date(now(), learned("2025-03-01")) is None
    assert refresh.out_of_date(now(**done), learned("2025-06-01")) is None
    assert refresh.out_of_date(now(**done), learned("2025-03-01")) == (
        'closed as completed on 2025-06-01 by pull request #9 "Quote paths"'
    )
    assert "wrote again, last on 2025-03-01" in str(refresh.out_of_date(now(), learned("2025-02-01")))


def test_words_the_crew_never_read_make_a_learning_out_of_date_until_it_is_checked() -> None:
    long = now(comments={"nodes": [reply("2025-03-01", "x" * replay.MAINTAINER_CHARS + " leave it open")]})
    assert "had read only the first 3000" in str(refresh.out_of_date(long, learned("2025-03-01")))
    assert refresh.out_of_date(long, learned("2025-03-01", "checked")) is None


def test_the_new_version_is_written_from_everything_known_and_marked_with_its_day(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    meko = FakeMeko()
    agents = FakeAgents(meko)
    memory = CollectiveMemory(meko, cloud=False)
    memory.save(learning_text(1, 1, "spaces: not supported", "2025-03-01", "answered"), {}, {})
    done = now(**COMPLETED, closedAt="2025-06-01T00:00:00Z", closed_by=PULL)
    monkeypatch.setattr(refresh, "fetch_now", lambda number: done)
    monkeypatch.setattr(refresh, "released_in", lambda pull, merged: "0.9.9")
    monkeypatch.setattr(refresh, "Meko", lambda: meko)
    monkeypatch.setattr(refresh, "loaded_datapack", lambda name: {"datapack_id": name})
    monkeypatch.setattr(refresh, "RUNS", tmp_path)
    monkeypatch.setattr(replay, "run_agent", agents.run)
    out = tmp_path / "refresh.jsonl"
    monkeypatch.setattr(sys, "argv", ["refresh", "--out", str(out)])
    refresh.main()
    ((_, _, given),) = agents.seen
    assert "Paths are quoted now." in given
    assert "released in uv 0.9.9" in given
    (newest,) = memory.learnings_of(1, {"datapack_id": "d"})
    assert newest.checked
    record = json.loads(out.read_text())
    assert (record["ticket"], record["learning_answered_at"]) == (1, "2025-06-01")
    assert record["github"].startswith("closed as completed on 2025-06-01")


def test_the_shipped_learnings_are_up_to_date_and_the_replay_knows_nothing_of_it() -> None:
    replayed = load_records(RESULTS / "v2-warm-local.jsonl")
    refreshed = load_records(RESULTS / "v2-refresh.jsonl")
    shipped = {v["reported_as"]: v for v in newest_learnings([*replayed.values(), *refreshed.values()])}
    assert len(shipped) == 22
    for number, record in refreshed.items():
        assert shipped[number]["learning"] == record["learning"]
        assert shipped[number]["checked_at"] == record["learning_checked_at"]
    # Closed as completed after the replay's last answer: a feature that has shipped must not be called missing.
    assert {1495, 4422, 5107, 10008} <= set(refreshed)
    used = {u["memory_id"] for r in replayed.values() for u in r["learnings_used"]}
    assert not used & {v["memory_id"] for r in refreshed.values() for v in saved_learnings(r)}


def test_the_pack_to_share_holds_the_newest_learnings_with_their_dates() -> None:
    files = ("v2-warm-local.jsonl", "v2-refresh.jsonl")
    records = [r for file in files for r in load_records(RESULTS / file).values()]
    documents = learning_documents(records)
    assert len(documents) == 22
    text = documents["uv-1495-learning-from-uv-1495.txt"]
    assert text.startswith("Known issue uv#1495: (checked 2026-12-24) ")
    assert "released in uv 0.11.25" in text
    assert all("(also reported as" in t or "ed 20" in t[:60] for t in documents.values())
