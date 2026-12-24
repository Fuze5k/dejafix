"""The triage command on an issue the crew has never seen: what it shows, and what it learns from the answer."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeAgents, FakeMeko, issue, reply

from dejafix import replay, triage
from dejafix.memory import CollectiveMemory, learning_text

URL = "https://github.com/astral-sh/uv/issues/{}"


class Desk:
    """A maintainer's terminal: `answers` are typed at the prompts."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        self.meko = FakeMeko()
        self.agents = FakeAgents(self.meko)
        self.monkeypatch = monkeypatch
        self.incoming = issue(
            50, "2026-12-01", "spaces", [reply("2026-12-02", "Duplicate of #1, secret answer")]
        )
        monkeypatch.setattr(
            triage, "fetch_by_number", lambda owner, name, numbers: {numbers[0]: self.incoming}
        )
        self.known = issue(1, "2025-01-01", "spaces", []) | {"closed_by": None}
        monkeypatch.setattr(triage, "fetch_now", lambda number: self.known)
        monkeypatch.setattr(triage, "Meko", lambda: self.meko)
        monkeypatch.setattr(triage, "loaded_datapack", lambda name: {"datapack_id": name})
        monkeypatch.setattr(triage, "RUNS", tmp_path / "runs")
        monkeypatch.setattr(replay, "run_agent", self.agents.run)

    def learn(self, *args: Any) -> None:
        CollectiveMemory(self.meko, cloud=False).save(learning_text(*args), {}, {})

    def triage(self, *extra: str, answers: tuple[str, ...] = ()) -> list[str]:
        """Run the command; returns the learnings it added."""
        before = set(self.meko.memories)
        typed = iter(answers)
        self.monkeypatch.setattr("builtins.input", lambda _: next(typed))
        self.monkeypatch.setattr(sys, "argv", ["triage", URL.format(self.incoming["number"]), *extra])
        triage.main()
        return [m["data"] for key, m in self.meko.memories.items() if key not in before]


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Desk:
    return Desk(monkeypatch, tmp_path)


def test_a_known_issue_is_shown_with_its_source_and_filed_when_approved(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.learn(1, 1, "spaces: quote the path")
    (learning,) = desk.triage(answers=("y",))
    shown = capsys.readouterr().out
    assert "Verdict: known issue uv#1" in shown
    assert "written from the answer on uv#1" in shown
    assert learning.startswith("Known issue uv#1: (also reported as uv#50) ")
    assert set(desk.meko.promoted) == set(desk.meko.memories)


def test_the_next_agent_finds_what_was_just_approved(desk: Desk) -> None:
    (learning,) = desk.triage(answers=("y",))
    assert learning.startswith("Known issue uv#50: ")
    desk.incoming = issue(51, "2026-12-03", "spaces", [])
    desk.agents.seen.clear()
    desk.triage("--skip")
    assert learning in desk.agents.seen[0][2]


def test_a_rejected_draft_teaches_the_maintainers_own_answer(desk: Desk) -> None:
    desk.learn(1, 1, "spaces: quote the path")
    desk.agents.blind = {50}
    (learning,) = desk.triage(answers=("x", "n", "Duplicate of #1: upgrade to 2.0"))
    assert learning.startswith("Known issue uv#1: (also reported as uv#50) ")
    assert "upgrade to 2.0" in learning


def test_nothing_is_learned_without_a_decision(desk: Desk) -> None:
    desk.learn(1, 1, "spaces: quote the path")
    assert desk.triage(answers=("s",)) == []
    assert desk.triage(answers=("n", "")) == []


def test_the_agents_never_see_the_replies_on_github(desk: Desk, capsys: pytest.CaptureFixture[str]) -> None:
    desk.triage(answers=("y",))
    assert not any("secret answer" in text for _, _, text in desk.agents.seen)
    assert "maintainers have replied 1 times" in capsys.readouterr().out


def test_what_the_maintainers_did_is_told_after_the_decision(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.learn(1, 1, "spaces: quote the path")
    closed = [reply("2026-12-02", "Duplicate of #1")]
    desk.incoming = issue(50, "2026-12-01", "spaces", closed, closed="2026-12-02")
    shown_before: list[str] = []
    desk.monkeypatch.setattr(
        triage, "decide", lambda *_: (shown_before.append(_out(capsys)), ("skip", ""))[1]
    )
    desk.triage()
    assert "What the maintainers did" not in shown_before[0] and "2026-12-02" not in shown_before[0]
    assert "closed as a duplicate of uv#1 on 2026-12-02. The crew named the same issue." in _out(capsys)
    assert not any("Duplicate of #1" in text or "2026-12-02" in text for _, _, text in desk.agents.seen)


def _out(capsys: pytest.CaptureFixture[str]) -> str:
    return capsys.readouterr().out


def test_a_redraft_gets_the_reviewers_points_and_is_what_you_approve(desk: Desk) -> None:
    desk.learn(1, 1, "spaces: quote the path")
    desk.agents.points = [["nobody asked for a thumbs-up"]]
    (learning,) = desk.triage(answers=("r", "y"))
    solvers = [text for _, role, text in desk.agents.seen if role == "solver"]
    assert len(solvers) == 2
    assert "nobody asked for a thumbs-up" not in solvers[0]
    assert "nobody asked for a thumbs-up" in solvers[1]
    assert "Write the reply again" in learning  # the fake reply repeats its task: it is the second draft


def test_the_crew_is_told_that_a_known_issue_is_closed_as_a_duplicate(desk: Desk) -> None:
    rule = "this issue is closed as a duplicate of uv#1. So the reply must not say that this issue stays open"
    desk.triage("--skip")
    assert not any(rule in text for _, _, text in desk.agents.seen)
    desk.learn(1, 1, "spaces: quote the path")
    desk.incoming = issue(51, "2026-12-03", "spaces", [])
    desk.agents.points = [["too long"]]
    desk.agents.seen.clear()
    desk.triage(answers=("r", "s"))
    told = [role for _, role, text in desk.agents.seen if rule in text]
    assert told == ["solver", "reviewer", "solver", "reviewer"]


def test_a_triage_that_stopped_goes_on_without_paying_twice(desk: Desk, tmp_path: Path) -> None:
    desk.learn(1, 1, "spaces: quote the path")
    desk.agents.fail = ["50-reviewer"]
    with pytest.raises(SystemExit, match="go on with --resume runs/triage-50-"):
        desk.triage(answers=("y",))
    (folder,) = (tmp_path / "runs").iterdir()
    desk.agents.seen.clear()
    out = tmp_path / "out.jsonl"
    (learning,) = desk.triage("--resume", str(folder), "--record", str(out), answers=("y",))
    # The check that had failed, and the learning.
    assert [role for _, role, _ in desk.agents.seen] == ["reviewer", "reviewer"]
    assert learning.startswith("Known issue uv#1: (also reported as uv#50) ")
    record = json.loads(out.read_text())
    assert record["recorded_at"].replace(":", "") == folder.name.removeprefix("triage-50-")
    assert record["resumed_at"] >= record["recorded_at"]


def test_only_the_same_issues_triage_can_be_resumed(desk: Desk, tmp_path: Path) -> None:
    (tmp_path / "triage-51-2026-12-24T000000Z").mkdir()
    with pytest.raises(SystemExit, match="not the folder of a triage of uv#50"):
        desk.triage("--resume", str(tmp_path / "triage-51-2026-12-24T000000Z"))


def test_a_redraft_is_offered_only_when_the_reviewer_has_points(desk: Desk) -> None:
    desk.learn(1, 1, "spaces: quote the path")
    desk.triage(answers=("r", "s"))
    assert sum(role == "solver" for _, role, _ in desk.agents.seen) == 1


def test_an_answer_from_before_the_issue_was_completed_is_called_old(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.learn(1, 1, "spaces: not supported", "2025-01-05")
    desk.known |= {"state": "CLOSED", "stateReason": "COMPLETED", "closedAt": "2025-06-01T00:00:00Z"}
    desk.triage("--skip")
    solver = next(text for _, role, text in desk.agents.seen if role == "solver")
    assert "uv#1 has moved on since that answer of 2025-01-05: closed as completed on 2025-06-01" in solver
    assert "Note: uv#1 has moved on" in capsys.readouterr().out
    desk.known |= {"closedAt": "2025-01-03T00:00:00Z"}
    desk.agents.seen.clear()
    desk.triage("--skip")
    assert not any("moved on" in text for _, _, text in desk.agents.seen)


def test_the_published_record_holds_no_text_of_the_issue(desk: Desk, tmp_path: Path) -> None:
    desk.learn(1, 1, "spaces: quote the path")
    desk.monkeypatch.setattr(desk.agents, "_solver", lambda *_: ({"reply": "tracked in uv#1"}, [], ""))
    desk.triage("--record", str(tmp_path / "out.jsonl"), answers=("n", "Duplicate of #1"))
    (line,) = (tmp_path / "out.jsonl").read_text().splitlines()
    record = json.loads(line)
    assert (record["ticket"], record["known_issue"], record["decision"]) == (50, 1, "correct")
    assert record["drafts"] == [{"reply": "tracked in uv#1", "approved": True, "problems": []}]
    assert "It is about spaces" not in json.dumps({k: v for k, v in record.items() if k != "learning"})
    assert "secret answer" not in line


@pytest.mark.parametrize(
    "url", ["uv#50", "https://github.com/astral-sh/uv/pull/50", "https://github.com/a/b/issues/1"]
)
def test_other_addresses_are_refused(url: str) -> None:
    with pytest.raises(SystemExit):
        triage.parse_url(url)
