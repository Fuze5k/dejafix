"""A small world to replay: made-up issues, a Meko that keeps memories in a list, and agents that only repeat what
they were given, so whatever reaches an agent can be read back from its answer.

Every piece of text carries the day it was written as `[2025-03-01]`: a replay that lets later words through
shows them."""

from __future__ import annotations

import re
import sys
from typing import Any, Self

import pytest

from dejafix import replay
from dejafix.agents import AgentRun

DAY = re.compile(r"\[(\d{4}-\d\d-\d\d)\]")


def reply(day: str, text: str, who: str = "MEMBER") -> dict[str, Any]:
    return {
        "authorAssociation": who,
        "author": {"login": "x"},
        "body": f"{text} [{day}]",
        "createdAt": f"{day}T12:00:00Z",
    }


def issue(
    number: int,
    day: str,
    topic: str,
    comments: list[dict[str, Any]],
    *,
    closed: str | None = None,
    **history: Any,
) -> dict[str, Any]:
    """An issue as GitHub returns it today: under its last title, with every comment."""
    titles = [(day, f"{topic} breaks [{day}]"), *history.get("titles", [])]
    bodies = [(day, f"It is about {topic} [{day}]"), *history.get("bodies", [])]
    return {
        "number": number,
        "title": titles[-1][1],
        "body": bodies[-1][1],
        "url": f"https://github.com/astral-sh/uv/issues/{number}",
        "createdAt": f"{day}T00:00:00Z",
        "closedAt": f"{closed}T12:00:01Z" if closed else None,
        "state": "CLOSED" if closed else "OPEN",
        "stateReason": "DUPLICATE" if closed else None,
        "comments": {"nodes": comments},
        "timelineItems": {"nodes": []},
        "history": {
            "title": [{"at": f"{d}T00:00:00Z", "text": t} for d, t in titles],
            "body": [{"at": f"{d}T00:00:00Z", "text": t} for d, t in bodies],
        },
    }


@pytest.fixture
def pool() -> dict[int, dict[str, Any]]:
    """#1 is asked in January and first answered in March; people ask it again before, between and after."""
    issues = [
        issue(
            1,
            "2025-01-01",
            "spaces",
            [
                reply("2025-01-02", "me too", who="NONE"),
                reply("2025-03-01", "quote the path"),
                reply("2025-05-01", "fixed in 2.0"),
            ],
            titles=[("2025-06-01", "quote paths with spaces [2025-06-01]")],
            bodies=[("2025-06-02", "It is about spaces, see the fix [2025-06-02]")],
        ),
        issue(2, "2025-02-01", "spaces", [reply("2025-02-02", "tracked in #1")], closed="2025-02-02"),
        issue(3, "2025-02-05", "colours", [reply("2025-02-06", "use a theme, see #77")]),
        issue(4, "2025-02-10", "spaces", [reply("2025-02-11", "Duplicate of #1")], closed="2025-02-11"),
        issue(5, "2025-04-01", "spaces", [reply("2025-04-02", "Duplicate of #1")], closed="2025-04-02"),
        issue(6, "2025-05-10", "spaces", [reply("2025-05-11", "Duplicate of #1")], closed="2025-05-11"),
    ]
    return {i["number"]: i for i in issues}


@pytest.fixture
def stream(pool: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    roles = {1: "first", 3: "new"}
    return [
        {"number": n, "role": roles.get(n, "repeat"), "created_at": i["createdAt"]}
        | ({} if n in roles else {"expect": 1})
        for n, i in pool.items()
    ]


class FakeMeko:
    """The part of Meko's tools the replay calls. A search finds the memories that share a topic word."""

    TOPICS = ("spaces", "colours")

    def __init__(self) -> None:
        self.memories: dict[str, dict[str, Any]] = {}
        self.promoted: list[str] = []
        self.newest_only = False
        self.log: list[tuple[str, dict[str, Any]]] = []
        self.calls = self.rate_limited = self.retried = 0

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def tools(self) -> list[dict[str, Any]]:
        return [
            {"name": n} for n in ("context_search", "knowledgebase_search", "memory_add", "memory_promote")
        ]

    def call(self, tool: str, **args: Any) -> Any:
        self.calls += 1
        self.log.append((tool, args))
        return getattr(self, f"_{tool}")(**args)

    def _conversation_create(self, session_id: str, **_: Any) -> dict[str, str]:
        return {"id": session_id}

    def _conversation_add_message(self, seed: str, **_: Any) -> dict[str, str]:
        return {"id": seed, "message_id": seed}

    def _artifact_put(self, **_: Any) -> dict[str, str]:
        return {"content_hash": "0" * 64}

    def _memory_add(self, text: str, **_: Any) -> dict[str, Any]:
        memory_id = f"m{len(self.memories) + 1}"
        self.memories[memory_id] = {"id": memory_id, "data": text, "created_at": f"{len(self.memories):04}"}
        return {"results": [{"id": memory_id}]}

    def _memory_promote(self, memory_ids: list[str], **_: Any) -> dict[str, Any]:
        self.promoted += memory_ids
        return {"inserted_ids": memory_ids, "updated_ids": []}

    def promoted_memories(self, datapack_id: str) -> list[dict[str, Any]]:
        return [self.memories[m] for m in self.promoted]

    def _memory_get_all(self, page: int = 1, page_size: int = 20, **_: Any) -> dict[str, Any]:
        """As Meko Cloud pages it; `newest_only` as the local Meko does: 20 rows, whatever page is asked."""
        rows = [self.memories[m] for m in reversed(self.promoted)]
        size, start = (20, 0) if self.newest_only else (page_size, (page - 1) * page_size)
        return {
            "promoted_memories": rows[start : start + size],
            "total": len(rows),
            "total_pages": -(-len(rows) // size) or 1,
        }

    def _context_search(self, query: str, **_: Any) -> dict[str, Any]:
        topics = [t for t in self.TOPICS if t in query]
        texts = [self.memories[m]["data"] for m in self.promoted]
        hits = [{"chunk_text": text} for text in texts if any(t in text for t in topics)]
        return {"results": {"knowledge_base": hits}}


class FakeAgents:
    """Agents that repeat what reached them. `seen` keeps it, per run: (ticket, role, text)."""

    def __init__(self, meko: FakeMeko) -> None:
        self.meko = meko
        self.seen: list[tuple[int, str, str]] = []
        self.blind: set[int] = set()  # tickets whose triage does not recognise what it finds
        self.fail: list[str] = []  # labels whose next run fails
        self.points: list[list[str]] = []  # what the reviewer objects to, draft by draft

    def run(
        self, role: str, task: str, ids: dict[str, str], tools_: list[str], label: str, **_: Any
    ) -> AgentRun:
        if label in self.fail:
            self.fail.remove(label)
            raise RuntimeError(f"{label}: the agent failed")
        number = int(label.split("-")[0])
        answer, calls, seen = getattr(self, f"_{role}")(number, task)
        self.seen.append((number, role, seen))
        return AgentRun(
            role=role,
            model="fake",
            answer=answer | {"reasoning": "r", "plan": "p"},
            seconds=1.0,
            turns=1,
            tool_calls=len(calls),
            usage={
                "input_tokens": 10,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
                "output_tokens": 1,
            },
            cost_usd=0.001,
            models=["fake"],
            calls=calls,
        )

    def _triage(self, number: int, task: str) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
        title = task.splitlines()[0]
        hits = self.meko.call("context_search", query=title)["results"]["knowledge_base"]
        texts = [hit["chunk_text"] for hit in hits]
        named = re.match(r"Known issue uv#(\d+):", texts[0]) if texts else None
        known = named is not None and number not in self.blind
        answer = {"verdict": "known" if known else "new", "known_issue": int(named[1]) if known else None}
        call = {"tool": "context_search", "query": title, "force_source": "knowledge_base"}
        return answer, [call], "\n".join([task, *texts])

    def _solver(self, _: int, task: str) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
        return {"reply": task}, [], task

    def _reviewer(self, number: int, task: str) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
        marker = "The uv maintainers' reply on this issue (the final word):\n"
        if marker not in task:
            points = self.points.pop(0) if self.points else []
            return {"approved": not points, "problems": points, "learning": None}, [], task
        title = task.splitlines()[0]
        learning = f"Known issue uv#{number}: {title} -> {task.split(marker)[1]}"
        return {"approved": False, "learning": learning}, [], task


class World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any, pool: Any, stream: Any) -> None:
        self.meko = FakeMeko()
        self.agents = FakeAgents(self.meko)
        self.pool = pool
        self.tmp_path = tmp_path
        self.monkeypatch = monkeypatch
        links = {t["number"]: t["expect"] for t in stream if "expect" in t}
        for name, value in {
            "Meko": lambda: self.meko,
            "run_agent": self.agents.run,
            "load_pool": lambda: pool,
            "load_links": lambda: links,
            "load_stream": lambda: stream,
            "loaded_datapack": lambda name: {"datapack_id": name},
            "RUNS": tmp_path / "runs",
        }.items():
            monkeypatch.setattr(replay, name, value)
        monkeypatch.setattr(replay, "RETRY_WAIT", 0, raising=False)
        (tmp_path / "runs").mkdir()

    def replay(self, *extra: str, memory: str = "on") -> dict[int, dict[str, Any]]:
        """Run the replay's own command on the whole stream and return its records by ticket."""
        tickets = ",".join(f"{n}:full" for n in self.pool)
        argv = ["replay", "--datapack", "pack", "--memory", memory, "--tickets", tickets, "--max-runs", "99"]
        self.monkeypatch.setattr(sys, "argv", [*argv, *extra])
        replay.main()
        (out,) = (self.tmp_path / "runs").glob("replay-*.jsonl")
        records = [replay.json.loads(line) for line in out.read_text().splitlines()]
        return {r["ticket"]: r for r in records}


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Any, pool: Any, stream: Any) -> World:
    return World(monkeypatch, tmp_path, pool, stream)


def days(text: str) -> list[str]:
    return DAY.findall(text)
