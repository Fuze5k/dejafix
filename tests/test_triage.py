"""The triage command on an issue the crew has never seen: what it shows, and what it learns from the answer."""

from __future__ import annotations

import sys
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


@pytest.mark.parametrize(
    "url", ["uv#50", "https://github.com/astral-sh/uv/pull/50", "https://github.com/a/b/issues/1"]
)
def test_other_addresses_are_refused(url: str) -> None:
    with pytest.raises(SystemExit):
        triage.parse_url(url)
