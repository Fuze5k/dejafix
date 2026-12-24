"""The published records themselves: no ticket was answered from words written after it was opened."""

from __future__ import annotations

from typing import Any

import pytest

from dejafix.judge import load_records
from dejafix.memory import saved_learnings
from dejafix.numbers import RESULTS, early_repeats, late_learnings
from dejafix.replay import all_runs
from dejafix.tickets import load_stream

WARM = ("v2-warm-local.jsonl", "v2-warm-cloud.jsonl")


@pytest.fixture(params=WARM)
def warm(request: pytest.FixtureRequest) -> dict[int, dict[str, Any]]:
    path = RESULTS / request.param
    if not path.exists():
        pytest.skip(f"{path.name} is not recorded yet")
    return load_records(path)


def test_the_run_covers_the_whole_stream(warm: dict[int, dict[str, Any]]) -> None:
    assert list(warm) == [t["number"] for t in load_stream()]


def test_every_learning_used_was_answered_before_the_ticket_was_opened(
    warm: dict[int, dict[str, Any]],
) -> None:
    assert any(r["learnings_used"] for r in warm.values())
    assert late_learnings(warm) == []


def test_the_newest_answer_of_the_day_was_used(warm: dict[int, dict[str, Any]]) -> None:
    """A recognised ticket got, from each report of its issue, the last version answered before it was opened."""
    versions = [v for r in warm.values() for v in saved_learnings(r)]
    for record in warm.values():
        if not record["learnings_used"]:
            continue
        newest: dict[int, str] = {}
        for v in sorted(versions, key=lambda v: v["answered_at"]):
            if v["filed_under"] == record["triage"]["known_issue"] and v["answered_at"] < record["opened_at"]:
                newest[v["reported_as"]] = v["memory_id"]
        assert {u["memory_id"] for u in record["learnings_used"]} == set(newest.values()), record["ticket"]


def test_three_repeats_came_before_any_answer(warm: dict[int, dict[str, Any]]) -> None:
    assert early_repeats(warm) == [11027, 11300, 16413]


def test_every_run_used_the_same_model_and_claude_code(warm: dict[int, dict[str, Any]]) -> None:
    runs = [run for r in warm.values() for run in all_runs(r)]
    assert {tuple(run["models"]) for run in runs} == {("claude-haiku-5-5",)}
    assert {run["cli"] for run in runs} == {"2.1.326"}


def test_triage_searched_the_knowledge_base_only(warm: dict[int, dict[str, Any]]) -> None:
    calls = [c for r in warm.values() for run in r["runs"] if run["role"] == "triage" for c in run["calls"]]
    assert calls and {c["force_source"] for c in calls} == {"knowledge_base"}
