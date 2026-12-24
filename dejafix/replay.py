"""Replay old issues through the crew in the order in which things really happened, and record what it cost.

Two kinds of events, in date order (`tickets.timeline`):

- an issue was opened: triage searches Meko; the solver drafts a reply (reusing a known fix, or from the docs);
  when the fix was known, the reviewer checks the draft against it;
- its maintainers answered: for an issue the crew did not know, their reply is the human decision. The reviewer
  checks the draft against it and writes the learning, which is saved (memory_add) and promoted into the
  datapack's collective memory (memory_promote). When they answer again, the learning is updated.

So an issue opened before its problem was ever answered finds nothing in memory, as it would have on that day.
Agents only read Meko; every write is the pipeline's, after review.

Memory off (the cold run): no learning is looked up or saved, so every ticket takes the full path.

Usage: uv run python -m dejafix.replay --datapack dejafix-uv --tickets all --max-runs 160
       uv run python -m dejafix.replay --datapack dejafix-uv --tickets 6794:full,11300:triage --max-runs 10
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import time
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dejafix.agents import RUNS, run_agent
from dejafix.load_docs import loaded_datapack
from dejafix.meko import Meko
from dejafix.memory import CollectiveMemory, Learning, learning_text
from dejafix.tickets import (
    Event,
    as_of,
    known_before,
    link_as_of,
    load_links,
    load_pool,
    load_stream,
    maintainer_replies,
    ticket_text,
    timeline,
)

MAINTAINER_CHARS = 3000
RETRY_WAIT = 30  # seconds before an event that failed is tried once more


def issue_number(value: Any) -> int | None:
    """An agent's issue reference (6794, "6794", "uv#6794") as a number; None when it names none."""
    digits = re.sub(r"\D", "", str(value)) if value is not None else ""
    return int(digits) if digits else None


class State:
    """What the replay has done, on disk after every step: a run that stops goes on from there, and no agent
    answers the same question twice."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.path = folder / "state.json"
        saved = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.done: list[str] = saved.get("done", [])
        self.runs: dict[str, dict[str, Any]] = saved.get("runs", {})
        self.saved: dict[str, str] = saved.get("saved", {})
        self.ranks: dict[str, list[int | None]] = saved.get("ranks", {})
        self.records: dict[int, dict[str, Any]] = {int(k): v for k, v in saved.get("records", {}).items()}
        self.failures: list[dict[str, str]] = saved.get("failures", [])

    def write(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        keys = ("done", "runs", "saved", "ranks", "records", "failures")
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps({k: getattr(self, k) for k in keys}))
        part.replace(self.path)


class Crew:
    """The three agents on one datapack. It is given each issue only as it stood at the event's time."""

    def __init__(
        self, meko: Meko, datapack_id: str, max_runs: int, *, memory: bool, cloud: bool, state: State
    ) -> None:
        self.meko = meko
        self.datapack_id = datapack_id
        self.cloud = cloud
        self.runs_left = max_runs
        self.memory = memory
        self.collective = CollectiveMemory(meko, cloud=cloud)
        self.state = state
        self.tools = [t["name"] for t in meko.tools()]

    def harness_ids(self) -> dict[str, str]:
        ids = {"datapack_id": self.datapack_id, "agent_id": "dejafix_harness"}
        ids["conversation_id"] = self._conversation("dejafix_harness", 0, "Replay reports")
        return ids

    def _conversation(self, agent_id: str, number: int, title: str) -> str:
        return self.meko.call(
            "conversation_create",
            agent_id=agent_id,
            datapack_id=self.datapack_id,
            session_id=f"{self.datapack_id}-{number}-{agent_id}",
            title=title,
        )["id"]

    def _ids(self, role: str, number: int) -> dict[str, str]:
        agent_id = f"{role}_agent"
        return {
            "datapack_id": self.datapack_id,
            "agent_id": agent_id,
            "conversation_id": self._conversation(agent_id, number, f"uv#{number} {role}"),
        }

    def _run(
        self, role: str, number: int, at: str, task: str, tools: list[str] | None = None, label: str = ""
    ) -> dict[str, Any]:
        """One agent's turn on a ticket, saved as a turn of its Meko conversation."""
        label = label or f"{number}-{role}"
        if label in self.state.runs:
            return self.state.runs[label]
        if self.runs_left <= 0:
            raise SystemExit("run budget spent")
        self.runs_left -= 1
        ids = self._ids(role, number)
        run = run_agent(role, task, ids, self.tools, label=label, tools=tools, logs=self.state.folder)
        metadata = {
            "model": run.models,
            "usage": run.usage,
            "tool_calls": run.tool_calls,
            "seconds": run.seconds,
            "replayed_at": at,
        }
        plan = str(run.answer.get("plan") or "")
        message = self.meko.call(
            "conversation_add_message",
            **ids,
            input=task,
            output=json.dumps(run.answer),
            reasoning=str(run.answer.get("reasoning", "")),
            # Meko Cloud takes the plan as a list of sentences; the local Meko takes a string.
            plan=([plan] if plan else None) if self.cloud else plan,
            metadata=self.collective.metadata(metadata),
            # The session is part of it: the same issue triaged again another day is a turn of its own.
            seed=f"{self.state.folder.name}/{label}",
        )
        if self.cloud:
            # Meko Cloud keeps a trace per conversation: the agent's model spend goes on it, per turn.
            self.meko.call(
                "track_token_usage",
                **{k: ids[k] for k in ("datapack_id", "conversation_id")},
                name=f"{role} LLM Response",
                model=",".join(run.models) or run.model,
                input_tokens=run.usage["input_tokens"]
                + run.usage["cache_creation_input_tokens"]
                + run.usage["cache_read_input_tokens"],
                output_tokens=run.usage["output_tokens"],
                message_id=message["message_id"],
            )
        self.state.runs[label] = asdict(run) | {"tokens": run.tokens}
        self.state.write()
        return self.state.runs[label]

    def look(self, issue: dict[str, Any], at: str) -> tuple[dict[str, Any], list[Learning]]:
        """Triage: is it a known issue? The ticket's record so far, and the learnings of the issue it named."""
        number = issue["number"]
        triage = self._run("triage", number, at, ticket_text(as_of(issue, at)))
        named = issue_number(triage["answer"].get("known_issue"))
        claims_known = triage["answer"].get("verdict") == "known" and named is not None
        used = self.collective.learnings_of(named, self.harness_ids()) if self.memory and claims_known else []
        record: dict[str, Any] = {
            "ticket": number,
            "memory": self.memory,
            "opened_at": at,
            "triage": {k: triage["answer"].get(k) for k in ("verdict", "known_issue")}
            | {"learning_found": bool(used)},
            # Which learnings the crew answered from, and which issue's maintainers they were written from.
            "learnings_used": [{"memory_id": u.memory_id, "from_ticket": u.reported_as} for u in used],
            "runs": [triage],
        }
        return record, used

    def draft(
        self, issue: dict[str, Any], at: str, record: dict[str, Any], used: list[Learning], note: str = ""
    ) -> None:
        """The reply: from the learning, or from the docs; one that reuses a learning is reviewed against it.
        `note` is what the triage command adds for the solver and the reviewer (the replay adds nothing)."""
        number = issue["number"]
        text = ticket_text(as_of(issue, at))
        learning = "\n\n".join([*(item.text for item in used), *([note] if note else [])])
        if used:
            solver_task = f"{text}\n\nKnown issue's learning:\n{learning}"
            solver = self._run("solver", number, at, solver_task, tools=[])
        else:
            solver_task = f"{text}\n\nTriage result:\n{json.dumps(record['runs'][0]['answer'])}"
            solver = self._run("solver", number, at, solver_task)
        record["runs"].append(solver)
        record["reply"] = solver["answer"].get("reply")
        record["maintainer_needed"] = not used
        if used:
            review_task = (
                f"{text}\n\nSolver's draft:\n{json.dumps(solver['answer'])}"
                f"\n\nThe approved learning it reuses:\n{learning}"
            )
            reviewer = self._run("reviewer", number, at, review_task)
            record["runs"].append(reviewer)
            record["approved"] = reviewer["answer"].get("approved")

    def redraft(
        self, issue: dict[str, Any], at: str, record: dict[str, Any], used: list[Learning], note: str = ""
    ) -> None:
        """The solver writes the reply again with the reviewer's points on it, and the reviewer checks it again.
        Only the triage command asks for this: in the replay the reviewer's verdict is recorded and nothing more."""
        number = issue["number"]
        text = ticket_text(as_of(issue, at))
        learning = "\n\n".join([*(item.text for item in used), *([note] if note else [])])
        solver, reviewer = record["runs"][-2:]
        points = "\n".join(f"- {point}" for point in reviewer["answer"].get("problems") or [])
        turn = sum(run["role"] == "solver" for run in record["runs"]) + 1
        solver = self._run(
            "solver",
            number,
            at,
            f"{text}\n\nKnown issue's learning:\n{learning}"
            f"\n\nYour earlier draft:\n{json.dumps(solver['answer'])}\n\nThe reviewer's points on it:\n{points}"
            "\n\nWrite the reply again. Settle these points, and leave out what the learning does not say.",
            tools=[],
            label=f"{number}-solver-{turn}",
        )
        reviewer = self._run(
            "reviewer",
            number,
            at,
            f"{text}\n\nSolver's draft:\n{json.dumps(solver['answer'])}"
            f"\n\nThe approved learning it reuses:\n{learning}",
            label=f"{number}-reviewer-{turn}",
        )
        record["runs"] += [solver, reviewer]
        record["reply"] = solver["answer"].get("reply")
        record["approved"] = reviewer["answer"].get("approved")

    def opened(self, issue: dict[str, Any], at: str, steps: str = "full") -> dict[str, Any]:
        """An issue comes in: triage, a draft, and for a known issue the review against its learning."""
        record, used = self.look(issue, at)
        if steps == "full":
            self.draft(issue, at, record, used)
        return record

    def replied(self, issue: dict[str, Any], at: str, record: dict[str, Any]) -> bool:
        """The maintainers answered an issue the crew did not know: the review against their words so far, and
        the learning saved from them. False when there is nothing to do."""
        if not record.get("maintainer_needed"):
            return False
        number = issue["number"]
        past = as_of(issue, at)
        replies = "\n\n---\n\n".join(maintainer_replies(past, at))[:MAINTAINER_CHARS]
        link = link_as_of(issue, at)
        seen = record.get("answer_seen")
        if not replies or seen == [replies, link] or (seen and not self.memory):
            return False
        first = seen is None
        solver = next(r for r in record["runs"] if r["role"] == "solver")
        label = f"{number}-reviewer" if first else f"{number}-reviewer-{at.replace(':', '')}"
        reviewer = self.review(ticket_text(past), solver["answer"], replies, number, at, label)
        learning = reviewer["answer"].get("learning")
        note: dict[str, Any] = {}
        if self.memory and learning:
            triage = next(r for r in record["runs"] if r["role"] == "triage")
            queries = [c["query"] for c in triage["calls"] if c["tool"] == "context_search"]
            note = {
                "learning": learning,
                "learning_filed_under": link or number,
                # The date of the newest maintainers' words in it: nothing opened before this could know it.
                "learning_answered_at": at,
            } | self.save(label, link, learning, number, at, queries if first else None, update=not first)
        if first:
            record |= note
            record["answered_at"] = at
            record["approved"] = reviewer["answer"].get("approved")
            record["runs"].append(reviewer)
        else:
            record.setdefault("updates", []).append({"at": at, "run": reviewer} | note)
        record["answer_seen"] = [replies, link]
        return True

    def review(
        self, text: str, draft: dict[str, Any], decision: str, number: int, at: str, label: str
    ) -> dict[str, Any]:
        """The reviewer judges the draft against the maintainers' decision and writes the learning from it."""
        task = (
            f"{text}\n\nSolver's draft:\n{json.dumps(draft)}"
            f"\n\nThe uv maintainers' reply on this issue (the final word):\n{decision}"
        )
        return self._run("reviewer", number, at, task, label=label)

    def save(
        self,
        label: str,
        link: int | None,
        learning: str,
        number: int,
        at: str,
        missed_by: list[str] | None = None,
        *,
        update: bool = False,
    ) -> dict[str, Any]:
        """Save an approved learning, and show what it changed when the crew had missed a known issue.

        It is filed under the issue the maintainers' duplicate link names (then it is another report of that
        issue), or else under its own number. `missed_by` holds the searches of a triage that recognised
        nothing: when the memory did have the linked issue (a shortfall), the link is the human correction, and
        the same searches, run before and after, show the gain."""
        ids = self.harness_ids()
        missed = missed_by is not None and link is not None and label not in self.state.saved
        if missed and self.collective.learnings_of(link, ids):
            self.state.ranks[label] = self.collective.ranks(link, missed_by, ids)
        saved = self._save(label, link or number, learning, number, at, at if update else None)
        note: dict[str, Any] = {"learning_id": saved}
        if label in self.state.ranks:
            note["shortfall"] = {
                "canonical": link,
                "queries": missed_by,
                "rank_before": self.state.ranks[label],
                "rank_after": self.collective.ranks(link, missed_by, ids),
            }
            if self.cloud:
                note["shortfall"]["selflearning"] = self.verify_searches(missed_by)
        return note

    def _save(
        self, label: str, filed_under: int, learning: str, reported_as: int, at: str, updated: str | None
    ) -> str:
        """The maintainers' reply is the approval: save the learning and promote it into collective memory."""
        text = learning_text(filed_under, reported_as, learning, updated)
        ids = self._ids("reviewer", reported_as)
        if label not in self.state.saved:
            metadata = {
                "issue": filed_under,
                "reported_as": reported_as,
                "kind": "known_issue" if filed_under == reported_as else "known_issue_report",
                "approved_by": "maintainer",
                "answered_at": at,
            }
            self.state.saved[label] = self.collective.save(text, metadata, ids)
            self.state.write()
        if self.cloud:
            self.collective.file_as_document(text, self.state.saved[label], ids)
        return self.state.saved[label]

    def verify_searches(self, queries: list[str]) -> list[dict[str, Any]]:
        """Meko Cloud's own replay of the triage's searches now that the learning is filed: its band before
        (from the search log) and after (selflearning_verify)."""
        ids = self.harness_ids()
        base = {"datapack_id": ids["datapack_id"], "conversation_id": ids["conversation_id"]}
        rows = self.meko.call("selflearning_query_log", **base, band="all", last="1d")["rows"]
        checks: list[dict[str, Any]] = []
        for query in queries:
            row = next((r for r in rows if r["query"] == query and r["agent_id"] == "triage_agent"), None)
            if row is None:
                checks.append({"query": query, "logged": False})
                continue
            replay = self.meko.call("selflearning_verify", **base, log_id=row["id"])
            checks.append({"query": query, "logged": True, "band_before": row["band"], "verify": replay})
        return checks

    def selflearning_status(self) -> dict[str, Any]:
        """Meko Cloud's read of the datapack's context quality: strong and weak searches, and its to-dos."""
        ids = self.harness_ids()
        return self.meko.call(
            "selflearning_status", datapack_id=ids["datapack_id"], conversation_id=ids["conversation_id"]
        )

    def save_report(self, records: list[dict[str, Any]], name: str) -> dict[str, Any]:
        ids = self.harness_ids()
        payload = json.dumps(records, indent=1).encode()
        return self.meko.call(
            "artifact_put",
            **ids,
            filename=name,
            content_type="application/json",
            content_base64=base64.b64encode(payload).decode(),
        )


def score(
    record: dict[str, Any],
    ticket: dict[str, Any],
    stream: list[dict[str, Any]],
    pool: dict[int, dict[str, Any]],
    links: dict[int, int],
) -> None:
    """Grade the triage against GitHub's own record. The crew never sees this."""
    record["stream_role"] = ticket["role"]
    record["expect"] = ticket.get("expect")
    named = issue_number(record["triage"]["known_issue"])
    known = record["triage"]["learning_found"]
    if ticket["role"] == "repeat":
        # Right when the named issue is in the expected cluster; exact when it is the canonical itself.
        record["correct"] = known and links.get(named, named) == ticket["expect"]
        record["exact"] = known and named == ticket["expect"]
        record["memory_could_hold"] = known_before(ticket, stream, pool)
    else:
        record["correct"] = not known


def all_runs(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Every agent run a ticket cost, the later updates of its learning included."""
    return [*record["runs"], *(update["run"] for update in record.get("updates", []))]


def summary(records: list[dict[str, Any]]) -> str:
    """Tokens, cost and runs per role, and how many tickets triage got right, per stream role."""
    per_role: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        for run in record["runs"]:
            per_role[run["role"]].append(run)
        per_role["reviewer, updates"] += [update["run"] for update in record.get("updates", [])]
    lines = []
    for role, runs in per_role.items():
        if runs:
            tokens = sum(r["tokens"] for r in runs)
            cost = sum(r["cost_usd"] for r in runs)
            average = tokens / len(runs) / 1000
            lines.append(
                f"{role}: {len(runs)} runs, {tokens / 1000:.1f}k tokens (avg {average:.1f}k), ${cost:.4f}"
            )
    for kind in ("first", "repeat", "new"):
        group = [r for r in records if r["stream_role"] == kind]
        if group:
            right = sum(bool(r["correct"]) for r in group)
            exact = f", exact {sum(bool(r.get('exact')) for r in group)}" if kind == "repeat" else ""
            lines.append(f"{kind}: {right}/{len(group)} right{exact}")
    for had in ("answer", "link", "nothing"):
        group = [r for r in records if r.get("memory_could_hold") == had]
        if group:
            found = [r["ticket"] for r in group if r["correct"]]
            lines.append(
                f"  repeats opened when memory could hold {had}: {len(found)}/{len(group)} recognised"
            )
    calls = [c for runs in per_role.values() for r in runs for c in r["calls"]]
    loose = sum(c.get("force_source") != "knowledge_base" for c in calls if c["tool"] == "context_search")
    lines.append(f"Meko calls: {len(calls)}, context_search without force_source=knowledge_base: {loose}")
    total = sum(r["tokens"] for runs in per_role.values() for r in runs)
    cost = sum(r["cost_usd"] for runs in per_role.values() for r in runs)
    lines.append(
        f"total: {sum(len(v) for v in per_role.values())} runs, {total / 1000:.1f}k tokens, ${cost:.4f}"
    )
    return "\n".join(lines)


def handle(
    crew: Crew, event: Event, pool: dict[int, dict[str, Any]], steps: dict[int, str]
) -> dict[str, Any] | None:
    """One event. Returns the ticket's record when the event changed it."""
    records, issue = crew.state.records, pool[event.number]
    if event.kind == "opened":
        records[event.number] = crew.opened(issue, event.at, steps[event.number])
        return records[event.number]
    record = records[event.number]
    return record if crew.replied(issue, event.at, record) else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--datapack", default="dejafix-uv")
    parser.add_argument("--memory", choices=("on", "off"), default="on")
    parser.add_argument(
        "--tickets",
        required=True,
        help="`all`, or number:full|triage, comma-separated; replayed in date order",
    )
    parser.add_argument("--max-runs", type=int, default=10)
    parser.add_argument("--max-tokens", type=int, help="stop after the event that takes the batch past this")
    parser.add_argument("--resume", type=Path, help="the folder of a run that stopped: go on from there")
    args = parser.parse_args()
    stream = load_stream()
    if args.tickets == "all":
        steps = {t["number"]: "full" for t in stream}
    else:
        steps = {int(n): how for n, how in (item.split(":") for item in args.tickets.split(","))}
    tickets = {t["number"]: t for t in stream}
    pool = load_pool()
    links = load_links()
    datapack = loaded_datapack(args.datapack)
    cloud = datapack.get("where") == "cloud"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    state = State(args.resume or RUNS / f"replay-{args.datapack}-{args.memory}-{stamp}")
    with Meko() as meko:
        crew = Crew(
            meko, datapack["datapack_id"], args.max_runs, memory=args.memory == "on", cloud=cloud, state=state
        )
        for event in timeline(list(steps), pool):
            if event.key in state.done:
                continue
            for attempt in (1, 2):
                try:
                    record = handle(crew, event, pool, steps)
                    break
                except (RuntimeError, TypeError) as exc:
                    state.failures.append({"event": event.key, "error": str(exc)[:500]})
                    state.write()
                    print(f"ERROR {event.key}: {str(exc)[:300]}", flush=True)
                    if attempt == 2:
                        sys.exit(f"STOPPED: go on with --resume {state.folder}")
                    time.sleep(RETRY_WAIT)
            if record is not None:
                score(record, tickets[event.number], stream, pool, links)
                what = (
                    f"triage {record['triage']} correct={record['correct']}"
                    if event.kind == "opened"
                    else f"maintainers' answer {'updated' if record.get('updates') else 'saved'}"
                )
                print(
                    f"{event.at[:10]} uv#{event.number} {record['stream_role']} {event.kind}: {what}",
                    flush=True,
                )
            state.done.append(event.key)
            state.write()
            spent = sum(run["tokens"] for run in state.runs.values())
            if args.max_tokens and spent > args.max_tokens:
                sys.exit(f"STOPPED: {spent} tokens after {event.key}, over the limit {args.max_tokens}")
        records = [state.records[t["number"]] for t in stream if t["number"] in state.records]
        for record in records:
            record.pop("answer_seen", None)  # the maintainers' own words stay on GitHub
        out = state.folder.with_suffix(".jsonl")
        out.write_text("".join(json.dumps(record) + "\n" for record in records))
        artifact = crew.save_report(records, out.with_suffix(".json").name)
        if cloud:
            status = crew.selflearning_status()
            out.with_suffix(".selflearning.json").write_text(json.dumps(status, indent=1))
            print(f"self-learning: quality {status.get('quality')}, open fixes {status.get('open_fixes')}")
        print(
            f"Meko calls by the harness: {meko.calls}, rate-limited {meko.rate_limited}, retried {meko.retried}"
        )
    print(summary(records))
    print(f"{len(records)} tickets -> {out}; artifact {artifact['content_hash'][:12]}")


if __name__ == "__main__":
    main()
