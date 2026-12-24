"""One agent run, with a stand-in for the `claude` command that records how it was called."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from dejafix import agents

SCRIPT = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
count = len(list(here.glob("call-*")))
(here / f"call-{{count}}").write_text(json.dumps({{"args": sys.argv[1:], "task": sys.stdin.read()}}))
print((here / f"reply-{{count}}").read_text())
"""
IDS = {"datapack_id": "pack", "agent_id": "triage_agent", "conversation_id": "c"}
ALL_TOOLS = ["context_search", "knowledgebase_search", "memory_add"]


@pytest.fixture
def claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    import sys

    script = tmp_path / "claude"
    script.write_text(SCRIPT.format(python=sys.executable))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("DEJAFIX_CLAUDE", str(script))
    monkeypatch.setattr(agents, "client_token", lambda: "t")
    monkeypatch.setattr(agents, "server_url", lambda: "http://127.0.0.1:1/mcp")
    return tmp_path


def result(**fields: object) -> dict[str, object]:
    usage = dict.fromkeys(agents.USAGE_KEYS, 10)
    return {"type": "result", "usage": usage, "total_cost_usd": 0.5, "num_turns": 2} | fields


def search(chunks: list[str], *, wrapped: bool = True) -> list[dict[str, object]]:
    """A search and its reply, as Claude Code logs them: wrapped from the local Meko, bare from Meko Cloud."""
    found = {"results": {"knowledge_base": [{"chunk_text": c, "distance": 0.4} for c in chunks]}}
    call = {"type": "tool_use", "id": "u1", "name": "mcp__meko__context_search"}
    call["input"] = {"query": "q", "datapack_id": "pack", "force_source": "knowledge_base"}
    text = json.dumps({"result": json.dumps(found)} if wrapped else found)
    block = {"type": "tool_result", "tool_use_id": "u1", "content": text}
    return [
        {"type": "assistant", "message": {"content": [call]}},
        {"type": "user", "message": {"content": [block]}},
    ]


def write(folder: Path, number: int, events: list[dict[str, object]]) -> None:
    (folder / f"reply-{number}").write_text("\n".join(json.dumps(e) for e in events))


def test_an_agent_gets_only_its_own_tools(claude: Path) -> None:
    write(claude, 0, [*search(["Known issue uv#7: x", "docs"]), result(structured_output={"verdict": "new"})])
    run = agents.run_agent("triage", "the issue", IDS, ALL_TOOLS, "1-triage", logs=claude / "logs")
    call = json.loads((claude / "call-0").read_text())
    args = call["args"]
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--allowedTools") + 1] == "mcp__meko__context_search"
    assert "mcp__meko__memory_add" in args[args.index("--disallowedTools") + 1]
    assert args[args.index("--model") + 1] == "claude-haiku-5-5"
    assert call["task"] == "the issue"
    assert run.answer == {"verdict": "new"} and run.tokens == 40


@pytest.mark.parametrize("wrapped", [True, False])
def test_the_record_says_which_learnings_a_search_returned(claude: Path, wrapped: bool) -> None:
    write(
        claude,
        0,
        [
            *search(
                ["docs", "Known issue uv#7: x", "Known issue uv#7: (also reported as uv#9) y"],
                wrapped=wrapped,
            ),
            result(structured_output={}),
        ],
    )
    run = agents.run_agent("triage", "t", IDS, ALL_TOOLS, "1-triage", logs=claude / "logs")
    assert run.calls == [
        {
            "tool": "context_search",
            "query": "q",
            "force_source": "knowledge_base",
            "found": {
                "chunks": 3,
                "learnings": [
                    {"issue": 7, "reported_as": 7, "place": 2, "distance": 0.4},
                    {"issue": 7, "reported_as": 9, "place": 3, "distance": 0.4},
                ],
            },
        }
    ]


def test_an_oversized_reply_is_recorded_without_the_local_path(claude: Path) -> None:
    text = "Error: result (64,002 characters) exceeds maximum allowed tokens. Output has been saved to /home/me/x"
    events = [
        {
            "type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "1", "content": text}]},
        }
    ]
    assert agents.learnings_found(events) == {
        "1": {"error": "Error: result (64,002 characters) exceeds maximum allowed tokens."}
    }


def test_a_garbled_answer_gets_one_fresh_run_and_both_are_paid_for(claude: Path) -> None:
    write(claude, 0, [result(subtype=agents.SCHEMA_FAILED, is_error=True)])
    write(claude, 1, [result(structured_output={"verdict": "new"})])
    run = agents.run_agent("triage", "t", IDS, ALL_TOOLS, "1-triage", logs=claude / "logs")
    assert run.attempts == 2 and run.tokens == 80 and run.cost_usd == 1.0


def test_a_failed_run_is_an_error(claude: Path) -> None:
    write(claude, 0, [result(is_error=True, result="overloaded")])
    with pytest.raises(RuntimeError, match="1-triage"):
        agents.run_agent("triage", "t", IDS, ALL_TOOLS, "1-triage", logs=claude / "logs")
