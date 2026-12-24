"""Learnings as they are written and read back."""

from __future__ import annotations

import pytest
from conftest import FakeMeko

from dejafix.memory import CollectiveMemory, Learning, learning_text, restore, saved_learnings

IDS = {"datapack_id": "pack", "agent_id": "a", "conversation_id": "c"}


def test_the_pipeline_sets_the_issue_number() -> None:
    assert learning_text(1, 1, "Known issue uv#999: quote it") == "Known issue uv#1: quote it"
    assert learning_text(1, 2, "quote it") == "Known issue uv#1: (also reported as uv#2) quote it"
    assert learning_text(1, 1, "x", "2025-05-01T12:00:00Z") == "Known issue uv#1: (updated 2025-05-01) x"


def test_a_learning_says_whose_answer_it_holds() -> None:
    for reported_as in (1, 2):
        for updated in (None, "2025-05-01"):
            text = learning_text(1, reported_as, "(maybe) quote it", updated)
            assert Learning("m", text, "").reported_as == reported_as


def test_a_learning_says_which_day_its_words_are_from() -> None:
    dated = learning_text(1, 2, "x", "2025-05-01T12:00:00Z", "checked")
    assert dated == "Known issue uv#1: (also reported as uv#2; checked 2025-05-01) x"
    assert Learning("m", dated, "2026-01-01T00:00:00Z").day == "2025-05-01"
    assert Learning("m", learning_text(1, 1, "x"), "2026-01-01T00:00:00Z").day == "2026-01-01"


def test_readers_get_the_newest_version_of_each_report() -> None:
    meko = FakeMeko()
    memory = CollectiveMemory(meko, cloud=False)
    for args in ((1, 1, "old"), (1, 2, "other report"), (7, 7, "another issue"), (1, 1, "new", "2025-05-01")):
        memory.save(learning_text(*args), {}, IDS)
    texts = [learning.text for learning in memory.learnings_of(1, IDS)]
    assert texts == [
        "Known issue uv#1: (updated 2025-05-01) new",
        "Known issue uv#1: (also reported as uv#2) other report",
    ]
    assert memory.learnings_of(17, IDS) == []


def test_every_version_is_kept_in_the_record() -> None:
    record = {
        "ticket": 2,
        "learning_id": "a",
        "learning": "old",
        "learning_filed_under": 1,
        "learning_answered_at": "2025-01-01",
        "updates": [
            {
                "learning_id": "b",
                "learning": "new",
                "learning_filed_under": 1,
                "learning_answered_at": "2025-02-01",
            },
            {"at": "2025-03-01"},
        ],
    }
    assert [(v["memory_id"], v["answered_at"]) for v in saved_learnings(record)] == [
        ("a", "2025-01-01"),
        ("b", "2025-02-01"),
    ]


def test_a_new_datapack_starts_with_the_newest_answers_and_their_dates() -> None:
    first = {
        "learning_id": "a",
        "learning": "old",
        "learning_filed_under": 1,
        "learning_answered_at": "2025-01-01",
    }
    update = {
        "learning_id": "b",
        "learning": "new",
        "learning_filed_under": 1,
        "learning_answered_at": "2025-03-01",
    }
    other = {
        "learning_id": "c",
        "learning": "same",
        "learning_filed_under": 1,
        "learning_answered_at": "2025-02-01",
    }
    replayed = [{"ticket": 1, **first, "updates": [update]}, {"ticket": 2, **other}, {"ticket": 3}]
    meko = FakeMeko()
    assert restore(meko, replayed, IDS, cloud=False) == 2
    assert [m["data"] for m in meko.memories.values()] == [
        "Known issue uv#1: (also reported as uv#2; answered 2025-02-01) same",
        "Known issue uv#1: (answered 2025-03-01) new",
    ]

    refreshed = {"ticket": 1, **first, "learning": "shipped", "learning_checked_at": "2026-12-24"}
    meko = FakeMeko()
    assert restore(meko, [refreshed, *replayed], IDS, cloud=False) == 2
    texts = [learning.text for learning in CollectiveMemory(meko, cloud=False).learnings_of(1, IDS)]
    assert "Known issue uv#1: (checked 2026-12-24) shipped" in texts
    assert not any("old" in text or "new" in text for text in texts)


@pytest.mark.parametrize("cloud", [False, True])
def test_an_old_learning_is_still_found_after_a_hundred_others(cloud: bool) -> None:
    memory = CollectiveMemory(FakeMeko(), cloud=cloud)
    for issue in range(1, 131):
        memory.save(learning_text(issue, issue, "x"), {}, IDS)
    assert len(memory.learnings_of(1, IDS)) == 1


def test_a_list_that_comes_back_short_is_an_error_not_an_unknown_issue() -> None:
    meko = FakeMeko()
    meko.newest_only = True
    memory = CollectiveMemory(meko, cloud=True)
    for issue in range(1, 27):
        memory.save(learning_text(issue, issue, "x"), {}, IDS)
    with pytest.raises(RuntimeError, match="20 of 26"):
        memory.learnings_of(1, IDS)
