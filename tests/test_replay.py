"""The replay as a whole: what each agent could know when it answered, and what is learned from whom and when."""

from __future__ import annotations

import pytest
from conftest import World, days

from dejafix.agents import ROLES


def test_no_agent_is_given_words_written_after_the_issue_was_opened(world: World) -> None:
    """The defect of the first version: learnings held replies written after the repeat they answered."""
    world.replay()
    late = [
        (number, role, day)
        for number, role, text in world.agents.seen
        if role in ("triage", "solver")
        for day in days(text)
        if f"{day}T00:00:00Z" > world.pool[number]["createdAt"]
    ]
    assert late == []


def test_a_repeat_opened_before_any_answer_finds_nothing(world: World) -> None:
    record = world.replay()[2]
    assert record["triage"]["learning_found"] is False
    assert record["correct"] is False


def test_the_early_repeats_are_counted_apart(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    records = world.replay()
    held = {n: r["memory_could_hold"] for n, r in records.items() if r["stream_role"] == "repeat"}
    assert held == {2: "nothing", 4: "link", 5: "answer", 6: "answer"}
    printed = capsys.readouterr().out
    assert "could hold answer: 2/2 recognised" in printed
    assert "could hold nothing: 0/1 recognised" in printed


def test_a_maintainers_link_on_one_repeat_lets_the_next_be_recognised(world: World) -> None:
    record = world.replay()[4]
    assert record["triage"]["known_issue"] == 1
    assert [used["from_ticket"] for used in record["learnings_used"]] == [2]


def test_a_repeat_after_the_answer_reuses_it(world: World) -> None:
    record = world.replay()[5]
    assert record["correct"] and record["exact"]
    assert "quote the path [2025-03-01]" in record["reply"]
    assert "fixed in 2.0" not in record["reply"]


def test_a_second_answer_updates_the_learning(world: World) -> None:
    records = world.replay()
    assert [u["at"][:10] for u in records[1]["updates"]] == ["2025-05-01"]
    assert "fixed in 2.0 [2025-05-01]" in records[6]["reply"]
    newest = records[1]["updates"][-1]["learning_id"]
    assert newest in [used["memory_id"] for used in records[6]["learnings_used"]]
    assert records[1]["learning_id"] not in [used["memory_id"] for used in records[6]["learnings_used"]]


def test_every_learning_used_was_answered_before_the_ticket_was_opened(world: World) -> None:
    records = world.replay()
    answered = {
        version["learning_id"]: version["learning_answered_at"]
        for record in records.values()
        for version in [record, *record.get("updates", [])]
        if version.get("learning_id")
    }
    used = [(r["opened_at"], answered[u["memory_id"]]) for r in records.values() for u in r["learnings_used"]]
    assert used and all(answer < opened for opened, answer in used)


def test_only_a_maintainers_answer_becomes_a_learning(world: World) -> None:
    records = world.replay()
    texts = [memory["data"] for memory in world.meko.memories.values()]
    assert not any("me too" in text for text in texts)
    # Recognised repeats teach nothing new; the unrelated issue's learning stays under its own number, though
    # the maintainer pointed to another issue in passing.
    assert sorted(n for n, r in records.items() if r.get("learning_id")) == [1, 2, 3]
    assert records[3]["learning_filed_under"] == 3
    assert set(world.meko.memories) == set(world.meko.promoted)


def test_agents_can_only_read_meko() -> None:
    granted = {tool for role in ROLES.values() for tool in role["tools"]}
    assert granted == {"context_search", "knowledgebase_search"}


def test_without_memory_nothing_is_saved_or_recognised(world: World) -> None:
    records = world.replay(memory="off")
    assert world.meko.memories == {}
    assert not any(r["triage"]["learning_found"] for r in records.values())
    assert all(len(r["runs"]) == 3 and "updates" not in r for r in records.values())


def test_a_missed_repeat_is_filed_under_the_issue_the_maintainer_named(world: World) -> None:
    world.agents.blind = {5}
    record = world.replay()[5]
    assert record["correct"] is False
    assert record["learning_filed_under"] == 1
    assert world.meko.memories[record["learning_id"]]["data"].startswith(
        "Known issue uv#1: (also reported as uv#5) "
    )
    assert record["shortfall"]["canonical"] == 1
    assert record["shortfall"]["rank_after"] == [1]


def test_a_failed_agent_gets_one_more_try(world: World) -> None:
    world.agents.fail = ["4-solver"]
    records = world.replay()
    assert len(records) == 6 and len(records[4]["runs"]) == 3
    # The triage that had answered is not asked again.
    assert [role for number, role, _ in world.agents.seen if number == 4] == ["triage", "solver", "reviewer"]


def test_a_stopped_replay_goes_on_where_it_stopped(world: World) -> None:
    world.agents.fail = ["4-solver", "4-solver"]
    with pytest.raises(SystemExit, match="--resume"):
        world.replay()
    (folder,) = (path for path in (world.tmp_path / "runs").iterdir() if path.is_dir())
    records = world.replay("--resume", str(folder))
    assert len(records) == 6
    runs = [(number, role) for number, role, _ in world.agents.seen if role != "reviewer"]
    assert len(runs) == len(set(runs))
    assert len(world.meko.memories) == 4  # one per answer: #1 twice, #2, #3


def test_the_replays_agents_get_nothing_the_triage_command_adds(world: World) -> None:
    """The published runs were made without the command's sentence on closing a duplicate."""
    world.replay()
    assert not any("is closed as a duplicate of" in text for _, _, text in world.agents.seen)
