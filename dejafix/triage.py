"""Triage one GitHub issue the crew has never seen, and learn from what you decide.

    uv run triage https://github.com/astral-sh/uv/issues/23227

It reads the issue's title and text, shows what the crew's memory found and why the triage agent took it or left
it, and the drafted reply. Then you, the maintainer, decide: approve the draft, say what is right instead, or skip.
Only an approved or corrected answer becomes a learning, saved for every agent of the datapack. Nothing is ever
posted to GitHub: the tool only reads the issue.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import textwrap
from datetime import UTC, datetime
from typing import Any

from dejafix.agents import RUNS
from dejafix.fetch_issues import MAINTAINER, fetch_by_number, named_duplicate
from dejafix.github import GitHubError
from dejafix.load_docs import loaded_datapack
from dejafix.meko import Meko, MekoError
from dejafix.replay import Crew, State, issue_number
from dejafix.tickets import REPO, ticket_text

ISSUE_URL = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)/?(?:[?#].*)?$")
WIDTH = 100
CHOICES = {"y": "approve", "n": "correct", "s": "skip"}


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
            print(f"    #{hit['place']}  learning of uv#{hit['issue']}, distance {hit['distance']}")
        print(f"    {'and ' if learnings else ''}{docs} passages of the uv docs")


def show_verdict(record: dict[str, Any], triage: dict[str, Any], used: list[Any]) -> None:
    named = record["triage"]["known_issue"]
    verdict = {"docs": "answered by the docs", "new": "new: it needs a maintainer"}
    known = bool(used)
    print(
        f"\nVerdict: {f'known issue uv#{named}' if known else verdict.get(record['triage']['verdict'], 'new')}"
    )
    say(f"Why: {triage['answer'].get('reasoning', '')}")
    for learning in used:
        source = learning.reported_as
        print(f"\n  Reused learning, written from the answer on uv#{source}:")
        say(learning.text, 4)


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def decide(preset: str | None, correction: str | None) -> tuple[str, str]:
    """The maintainer's decision: what to do, and their own words when they correct the draft."""
    if correction:
        return "correct", correction
    if preset:
        return preset, ""
    print()
    while (
        choice := ask("Approve this reply? [y] yes  [n] no, I'll say what is right  [s] skip: ").lower()[:1]
    ) not in CHOICES:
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
    args = parser.parse_args()

    number = parse_url(args.url)
    try:
        issue = fetch(number)
        datapack = loaded_datapack(args.datapack)
        with Meko() as meko:
            run(meko, issue, datapack, args.preset, args.correct)
    except (GitHubError, MekoError, KeyError) as exc:
        raise SystemExit(f"triage: {exc.args[0] if exc.args else exc}") from exc


def run(
    meko: Meko, issue: dict[str, Any], datapack: dict[str, str], preset: str | None, correction: str | None
) -> dict[str, Any]:
    number, now = issue["number"], datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    state = State(RUNS / f"triage-{number}-{now.replace(':', '')}")
    cloud = datapack.get("where") == "cloud"
    crew = Crew(meko, datapack["datapack_id"], 4, memory=True, cloud=cloud, state=state)
    print(f"uv#{number}: {issue['title']}")
    print(f"  opened {issue['createdAt'][:10]}, {issue['url']}")
    answered = sum(c["authorAssociation"] in MAINTAINER for c in issue["comments"]["nodes"])
    if answered:
        print(f"  (maintainers have replied {answered} times on GitHub; the crew is not shown that)")

    print("\ntriage agent searches the shared memory ...", flush=True)
    record, used = crew.look(issue, now)
    triage = record["runs"][0]
    known = issue_number(record["triage"]["known_issue"]) if used else None
    show_search(triage)
    show_verdict(record, triage, used)
    print(f"\nsolver agent drafts a reply {'from it' if used else 'from the uv docs'} ...", flush=True)
    crew.draft(issue, now, record, used)
    solver = record["runs"][1]
    print("\nDraft reply")
    say(solver["answer"]["reply"], 4)
    if len(record["runs"]) > 2:
        problems = record["runs"][2]["answer"].get("problems") or []
        print(f"\n  reviewer agent: {'no objection' if record['approved'] else 'objects'}")
        for problem in problems:
            say(f"- {problem}", 4)

    record_file = state.folder / "record.json"
    record_file.write_text(json.dumps(record, indent=1))
    action, words = decide(preset, correction)
    if action == "skip":
        print("\nSkipped: nothing was learned, and nothing was posted to GitHub.")
        return record
    decision = solver["answer"]["reply"] if action == "approve" else words
    link = filed_under(action, words, issue, known)
    print("\nreviewer agent writes the learning from your answer ...", flush=True)
    text = ticket_text(issue)
    reviewer = crew.review(text, solver["answer"], decision, number, now, f"{number}-decision")
    learning = reviewer["answer"].get("learning")
    if not learning:
        print("The reviewer found nothing to learn in it. Nothing was saved.")
        return record
    queries = [c["query"] for c in triage["calls"] if c["tool"] == "context_search"]
    note = crew.save(f"{number}-decision", link, learning, number, now, queries if known is None else None)
    record |= {"decision": action, "learning": learning, "learning_filed_under": link or number} | note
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
    print("\nNothing was posted to GitHub.")
    spent = sum(run["tokens"] for run in state.runs.values())
    print(
        f"{len(state.runs)} agent runs, {spent / 1000:.1f}k tokens. Log: {state.folder.relative_to(RUNS.parent)}"
    )
    record_file.write_text(json.dumps(record, indent=1))
    return record


if __name__ == "__main__":
    main()
