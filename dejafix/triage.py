"""Triage one GitHub issue the crew has never seen, and learn from what you decide.

    uv run triage https://github.com/astral-sh/uv/issues/23227

It reads the issue's title and text, shows what the crew's memory found and why the triage agent took it or left
it, and the drafted reply. Then you, the maintainer, decide: approve the draft, have it written again with the
reviewer's points, say what is right instead, or skip. Only an approved or corrected answer becomes a learning,
saved for every agent of the datapack. After your decision it says what the maintainers did with the issue on GitHub,
if they did; the crew is never shown that. Nothing is ever posted to GitHub: the tool only reads the issue.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import textwrap
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dejafix.agents import RUNS
from dejafix.fetch_issues import MAINTAINER, canonical_of, fetch_by_number, named_duplicate
from dejafix.github import GitHubError
from dejafix.load_docs import loaded_datapack
from dejafix.meko import Meko, MekoError
from dejafix.memory import Learning
from dejafix.refresh import closing, fetch_now, out_of_date
from dejafix.replay import Crew, State, issue_number
from dejafix.tickets import REPO, ticket_text

ISSUE_URL = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)/?(?:[?#].*)?$")
WIDTH = 100
STAMP = "%Y-%m-%dT%H:%M:%SZ"
CHOICES = {"y": "approve", "r": "redraft", "n": "correct", "s": "skip"}
MAX_REDRAFTS = 2
# For the solver and the reviewer when the issue is a known one. Without it their replies left duplicates open "for a
# maintainer to decide" and asked for use cases nobody wanted.
CLOSES = """When this reply is posted, this issue is closed as a duplicate of uv#{0}. So the reply must not say that \
this issue stays open, or that a maintainer still has to decide, check or confirm something: uv#{0} is the place for \
that. It must not ask for use cases, votes or comments either, unless the learning says that the maintainers want \
them. When a status is old, give its date instead."""


def parse_url(url: str) -> int:
    match = ISSUE_URL.match(url.strip())
    if not match:
        raise SystemExit(f"not a GitHub issue address: {url}")
    if match[1] != REPO:
        raise SystemExit(f"this crew knows {REPO} only: its docs and its learnings are that project's")
    return int(match[2])


def fetch(number: int) -> dict[str, Any]:
    """The issue as it reads now. Its present title and text are its whole history as far as the crew goes."""
    owner, name = REPO.split("/")
    issue = fetch_by_number(owner, name, [number]).get(number)
    if issue is None:
        raise SystemExit(f"{REPO} has no issue #{number}")
    at = issue["createdAt"]
    issue["history"] = {k: [{"at": at, "text": issue[k] or ""}] for k in ("title", "body")}
    return issue


def say(text: str = "", indent: int = 2) -> None:
    pad = " " * indent
    for line in text.splitlines() or [""]:
        print(textwrap.fill(line, WIDTH, initial_indent=pad, subsequent_indent=pad) if line.strip() else "")


def show_search(triage: dict[str, Any]) -> None:
    """What each search of the shared memory returned: the learnings, with their place among all the hits."""
    print("\nWhat memory found")
    for call in triage["calls"]:
        found = call.get("found") or {}
        learnings = found.get("learnings", [])
        print(f"  search: {textwrap.shorten(call.get('query') or '', WIDTH - 12)}")
        if "chunks" not in found:
            print("    no readable result")
            continue
        docs = found["chunks"] - len(learnings)
        for hit in learnings:
            source = f" from uv#{hit['reported_as']}" if hit["reported_as"] != hit["issue"] else ""
            print(f"    #{hit['place']}  learning of uv#{hit['issue']}{source}, distance {hit['distance']}")
        print(f"    {'and ' if learnings else ''}{docs} passages of the uv docs")


def show_verdict(record: dict[str, Any], triage: dict[str, Any], used: list[Learning]) -> None:
    named = record["triage"]["known_issue"]
    verdict = {"docs": "answered by the docs", "new": "new: it needs a maintainer"}
    known = bool(used)
    print(
        f"\nVerdict: {f'known issue uv#{named}' if known else verdict.get(record['triage']['verdict'], 'new')}"
    )
    say(f"Why: {triage['answer'].get('reasoning', '')}")
    for learning in used:
        print(f"\n  Reused learning, written from the answer on uv#{learning.reported_as}:")
        say(learning.text, 4)


def show_draft(record: dict[str, Any], redrafts: int) -> list[str]:
    """The last draft and what the reviewer agent says of it. Returns the reviewer's points."""
    print("\nDraft reply" + (", written again" if redrafts else ""))
    say(record["reply"], 4)
    if record["runs"][-1]["role"] != "reviewer":
        return []
    points = record["runs"][-1]["answer"].get("problems") or []
    notes = f", {len(points)} note{'s' * (len(points) > 1)}" if points else ""
    print(
        f"\n  reviewer agent: {'no objection' if record['approved'] else 'objects'}{notes} (it advises, you decide)"
    )
    for point in points:
        say(f"- {point}", 4)
    return points


def moved_on(used: list[Learning], named: int) -> str:
    """What has happened to the known issue on GitHub since the learning was written, for the solver and for you."""
    own = next((learning for learning in used if learning.reported_as == named), used[0])
    issue = fetch_now(named)
    if not (why := out_of_date(issue, own)):
        return ""
    return f"uv#{named} has moved on since that answer of {own.day}: {why}. On GitHub now: {closing(issue)}."


def on_github(issue: dict[str, Any], known: int | None) -> str:
    """What the maintainers have done with the issue, next to what the crew said."""
    replied = sum(c["authorAssociation"] in MAINTAINER for c in issue["comments"]["nodes"])
    original = canonical_of(issue, REPO)
    if issue.get("stateReason") == "DUPLICATE" and original:
        did = f"closed as a duplicate of uv#{original} on {issue['closedAt'][:10]}"
        crew = (
            "named the same issue" if known == original else f"had named uv#{known}" if known else "missed it"
        )
        return f"{did}. The crew {crew}."
    if issue.get("closedAt"):
        return f"closed on {issue['closedAt'][:10]}, not as a duplicate."
    return f"still open, {replied} replies from the maintainers."


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def decide(preset: str | None, correction: str | None, can_redraft: bool) -> tuple[str, str]:
    """The maintainer's decision: what to do, and their own words when they correct the draft."""
    if correction:
        return "correct", correction
    if preset:
        return preset, ""
    print()
    redraft = "  [r] redraft with the reviewer's points" if can_redraft else ""
    prompt = f"Approve this reply? [y] yes{redraft}  [n] no, I'll say what is right  [s] skip: "
    while (choice := ask(prompt).lower()[:1]) not in CHOICES or (choice == "r" and not can_redraft):
        if not choice and not sys.stdin.isatty():
            return "skip", ""
    if CHOICES[choice] != "correct":
        return CHOICES[choice], ""
    print("The right answer, in your words (name the original with 'duplicate of #N' if there is one).")
    words = ask("> ")
    return ("correct", words) if words else ("skip", "")


def filed_under(action: str, words: str, issue: dict[str, Any], known: int | None) -> int | None:
    """The original issue the learning belongs to: the one an approved draft reused, or the one the maintainer
    named. None: the issue is its own."""
    if action == "approve":
        return known
    said = {"authorAssociation": next(iter(MAINTAINER)), "body": words}
    return named_duplicate(issue | {"comments": {"nodes": [said]}}, REPO)


def main() -> None:
    parser = argparse.ArgumentParser(prog="triage", description=__doc__.split("\n\n")[0])
    parser.add_argument("url", help=f"a {REPO} issue, https://github.com/{REPO}/issues/N")
    parser.add_argument(
        "--datapack",
        default=os.environ.get("DEJAFIX_DATAPACK", "dejafix-uv"),
        help="the crew's Meko datapack",
    )
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--approve", action="store_const", const="approve", dest="preset", help="don't ask")
    choice.add_argument("--skip", action="store_const", const="skip", dest="preset", help="learn nothing")
    choice.add_argument("--correct", metavar="ANSWER", help="reject the draft: this is the right answer")
    parser.add_argument(
        "--record",
        type=Path,
        default=os.environ.get("DEJAFIX_RECORD"),
        help="add this run, without the issue's text, to a file",
    )
    parser.add_argument(
        "--resume",
        type=Path,
        metavar="FOLDER",
        help="go on from a triage that stopped (its folder in runs/): its finished agent runs are not repeated",
    )
    args = parser.parse_args()

    number = parse_url(args.url)
    if args.resume and not (args.resume.name.startswith(f"triage-{number}-") and args.resume.is_dir()):
        raise SystemExit(f"not the folder of a triage of uv#{number}: {args.resume}")
    try:
        issue = fetch(number)
        datapack = loaded_datapack(args.datapack)
        with Meko() as meko:
            record = run(meko, issue, datapack, args.preset, args.correct, args.resume)
        if args.record:
            with args.record.open("a") as f:
                f.write(json.dumps(public_record(issue, record)) + "\n")
    except (GitHubError, MekoError, KeyError) as exc:
        raise SystemExit(f"triage: {exc.args[0] if exc.args else exc}") from exc
    except RuntimeError as exc:
        kept = args.resume or max(RUNS.glob(f"triage-{number}-*"), default=None)
        again = f"\nWhat was done is kept: go on with --resume {RUNS.name}/{kept.name}" if kept else ""
        raise SystemExit(f"triage: {exc}{again}") from exc


def utc_now() -> str:
    return datetime.now(UTC).strftime(STAMP)


def run(
    meko: Meko,
    issue: dict[str, Any],
    datapack: dict[str, str],
    preset: str | None,
    correction: str | None,
    resume: Path | None = None,
) -> dict[str, Any]:
    number, now = issue["number"], utc_now()
    folder = RUNS / f"triage-{number}-{now.replace(':', '')}"
    if resume:
        # The agents see the issue as it stood when that triage began.
        began = datetime.strptime(resume.name.removeprefix(f"triage-{number}-"), STAMP.replace(":", ""))
        folder, now, resumed = resume.resolve(), began.strftime(STAMP), now
    state = State(folder)
    cloud = datapack.get("where") == "cloud"
    crew = Crew(meko, datapack["datapack_id"], 4 + 2 * MAX_REDRAFTS, memory=True, cloud=cloud, state=state)
    print(f"uv#{number}: {issue['title']}")
    print(f"  opened {issue['createdAt'][:10]}, {issue['url']}")
    if resume:
        done = ", ".join(label.removeprefix(f"{number}-") for label in state.runs)
        print(f"  going on from the triage of {now[:16].replace('T', ' ')} UTC, done there: {done}")
    answered = sum(c["authorAssociation"] in MAINTAINER for c in issue["comments"]["nodes"])
    if answered:
        print(f"  (maintainers have replied {answered} times on GitHub; the crew is not shown that)")

    print("\ntriage agent searches the shared memory ...", flush=True)
    record, used = crew.look(issue, now)
    triage = record["runs"][0]
    known = issue_number(record["triage"]["known_issue"]) if used else None
    show_search(triage)
    show_verdict(record, triage, used)
    record["note"] = note = moved_on(used, known) if known else ""
    if note:
        print()
        say(f"Note: {note}")
    guide = "\n\n".join(filter(None, [note, CLOSES.format(known) if known else ""]))
    print(f"\nsolver agent drafts a reply {'from it' if used else 'from the uv docs'} ...", flush=True)
    crew.draft(issue, now, record, used, guide)
    points = show_draft(record, 0)

    redrafts = 0
    while True:
        (state.folder / "record.json").write_text(json.dumps(record, indent=1))
        action, words = decide(preset, correction, bool(points) and redrafts < MAX_REDRAFTS)
        if action != "redraft":
            break
        redrafts += 1
        print("\nsolver agent writes it again with the reviewer's points ...", flush=True)
        crew.redraft(issue, now, record, used, guide)
        points = show_draft(record, redrafts)
    record |= {"decision": action, "maintainer_words": words}
    if resume:
        record["resumed_at"] = resumed
    if action == "skip":
        print("\nSkipped: nothing was learned.")
    else:
        learn(crew, issue, record, known, now)
    if answered or issue.get("closedAt"):
        print(f"\nWhat the maintainers did on GitHub: {on_github(issue, known)}")
    print("Nothing was posted to GitHub.")
    spent = sum(run["tokens"] for run in state.runs.values())
    print(
        f"{len(state.runs)} agent runs, {spent / 1000:.1f}k tokens. Log: {state.folder.relative_to(RUNS.parent)}"
    )
    (state.folder / "record.json").write_text(json.dumps(record, indent=1))
    return record


def learn(crew: Crew, issue: dict[str, Any], record: dict[str, Any], known: int | None, now: str) -> None:
    """Your answer becomes a learning; when the crew had missed a known issue, its searches are run again."""
    number, action, words = issue["number"], record["decision"], record["maintainer_words"]
    solver = [run for run in record["runs"] if run["role"] == "solver"][-1]
    decision = record["reply"] if action == "approve" else words
    link = filed_under(action, words, issue, known)
    print("\nreviewer agent writes the learning from your answer ...", flush=True)
    label = f"{number}-decision"
    reviewer = crew.review(ticket_text(issue), solver["answer"], decision, number, now, label)
    record["runs"].append(reviewer)
    learning = reviewer["answer"].get("learning")
    if not learning:
        print("The reviewer found nothing to learn in it. Nothing was saved.")
        return
    queries = [c["query"] for c in record["runs"][0]["calls"] if c["tool"] == "context_search"]
    note = crew.save(label, link, learning, number, now, queries if known is None else None)
    record |= {"learning": learning, "learning_filed_under": link or number} | note
    print(f"\nLearned, for every agent of this datapack (memory {note['learning_id'][:8]}):")
    saved = crew.collective.learnings_of(link or number, crew.harness_ids())
    say(next(item.text for item in saved if item.memory_id == note["learning_id"]), 4)
    if "shortfall" in note:
        shortfall = note["shortfall"]
        print("\n  The searches that missed it, run again (place of the learning before -> now):")
        for query, before, after in zip(
            queries, shortfall["rank_before"], shortfall["rank_after"], strict=True
        ):
            print(f"    {before or 'not found'} -> {after or 'not found'}  {textwrap.shorten(query, 70)}")


def public_record(issue: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    """The run as `results/` keeps it: what the agents did and said, without the issue's text or the maintainers'
    words; those stay on GitHub."""
    triage, solvers = record["runs"][0], [r for r in record["runs"] if r["role"] == "solver"]
    checks = [r for r in record["runs"] if r["role"] == "reviewer"][: len(solvers)]
    known = issue_number(record["triage"]["known_issue"]) if record["learnings_used"] else None
    return {
        "ticket": issue["number"],
        "title": issue["title"],
        "opened": issue["createdAt"][:10],
        "recorded_at": record["opened_at"],
        **{k: record[k] for k in ("resumed_at",) if k in record},
        "verdict": record["triage"]["verdict"],
        "known_issue": known,
        "reasoning": triage["answer"].get("reasoning"),
        "searches": [{"query": c.get("query"), **(c.get("found") or {})} for c in triage["calls"]],
        "answered_from": [u["from_ticket"] for u in record["learnings_used"]],
        "note": record["note"],
        "drafts": [
            {"reply": solver["answer"]["reply"]}
            | (
                {"approved": check["answer"].get("approved"), "problems": check["answer"].get("problems")}
                if known
                else {}
            )
            for solver, check in zip(solvers, [*checks, *([{"answer": {}}] * len(solvers))], strict=False)
        ],
        "decision": record["decision"],
        "maintainer_words": record["maintainer_words"],
        **{k: record[k] for k in ("learning", "learning_filed_under", "shortfall") if k in record},
        "on_github": on_github(issue, known),
        "runs": [
            {k: run[k] for k in ("role", "tokens", "seconds", "cost_usd", "tool_calls", "turns", "cli")}
            for run in record["runs"]
        ],
    }


if __name__ == "__main__":
    main()
