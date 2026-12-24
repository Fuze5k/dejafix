"""Learnings as they are written and read back."""

from __future__ import annotations

from conftest import FakeMeko

from dejafix.memory import CollectiveMemory, Learning, learning_text, restore, saved_learnings


def test_the_pipeline_sets_the_issue_number() -> None:
    assert learning_text(1, 1, "Known issue uv#999: quote it") == "Known issue uv#1: quote it"
    assert learning_text(1, 2, "quote it") == "Known issue uv#1: (also reported as uv#2) quote it"
    assert learning_text(1, 1, "x", "2025-05-01T12:00:00Z") == "Known issue uv#1: (updated 2025-05-01) x"


def test_a_learning_says_whose_answer_it_holds() -> None:
    for reported_as in (1, 2):
        for updated in (None, "2025-05-01"):
            text = learning_text(1, reported_as, "(maybe) quote it", updated)
            assert Learning("m", text, "").reported_as == reported_as


def test_readers_get_the_newest_version_of_each_report() -> None:
    meko = FakeMeko()
    memory = CollectiveMemory(meko, cloud=False)
    for args in ((1, 1, "old"), (1, 2, "other report"), (7, 7, "another issue"), (1, 1, "new", "2025-05-01")):
        memory.save(learning_text(*args), {}, {})
    texts = [learning.text for learning in memory.learnings_of(1, {})]
    assert texts == [
        "Known issue uv#1: (updated 2025-05-01) new",
        "Known issue uv#1: (also reported as uv#2) other report",
    ]
    assert memory.learnings_of(17, {}) == []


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


def test_a_new_datapack_can_start_with_what_a_replay_learned() -> None:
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
    records = [{"ticket": 1, **first, "updates": [update]}, {"ticket": 2, **other}, {"ticket": 3}]
    meko = FakeMeko()
    assert restore(meko, records, {}, cloud=False) == 3
    assert [m["data"] for m in meko.memories.values()] == [
        "Known issue uv#1: old",
        "Known issue uv#1: (also reported as uv#2) same",
        "Known issue uv#1: (updated 2025-03-01) new",
    ]
