"""Bring the crew's learnings up to date with GitHub.

    uv run python -m dejafix.refresh --datapack dejafix-uv

A learning says what the maintainers had written on one day. The issue moves on: the feature ships, the maintainers
write again. This asks GitHub (read only) about every issue the crew learned from. Where the issue was closed as
completed after the learning, where the maintainers wrote more, or where the crew had read only a part of their
words, the reviewer writes the learning again, from all their replies and the pull request that closed the issue. It
is saved as one more version, marked with the day it was checked; the crew answers from the newest.

The replay (`dejafix.replay`) never uses this: there an answer counts only from the day it was written. `--out` keeps
the new learnings as records, and `dejafix.load_docs --learnings` loads them on top of a replay's.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dejafix.agents import RUNS
from dejafix.fetch_issues import MAINTAINER
from dejafix.github import graphql, rest
from dejafix.load_docs import loaded_datapack
from dejafix.meko import Meko
from dejafix.memory import KNOWN_PREFIX, Learning, learning_text
from dejafix.replay import MAINTAINER_CHARS, Crew, State
from dejafix.tickets import REPO, ticket_text

WORDS_CHARS = 9000  # the newest of the maintainers' words that the reviewer reads
PULL_CHARS = 1500

ISSUE = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) { issue(number: $number) {
    number title body url createdAt closedAt state stateReason
    comments(first: 100, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { authorAssociation body createdAt }
    }
    timelineItems(itemTypes: [CLOSED_EVENT], last: 1) {
      nodes { ... on ClosedEvent { closer { ... on PullRequest { number title body mergedAt } } } }
    }
  } }
}"""


def fetch_now(number: int) -> dict[str, Any]:
    """The issue as it stands today, with every comment and the pull request that closed it, if one did."""
    owner, name = REPO.split("/")
    variables: dict[str, Any] = {"owner": owner, "name": name, "number": number}
    issue = graphql(ISSUE, **variables)["repository"]["issue"]
    comments, page = issue["comments"]["nodes"], issue["comments"]["pageInfo"]
    while page["hasNextPage"]:
        more = graphql(ISSUE, **variables, after=page["endCursor"])["repository"]["issue"]["comments"]
        comments, page = comments + more["nodes"], more["pageInfo"]
    closers = [node.get("closer") for node in issue.pop("timelineItems")["nodes"]]
    return issue | {
        "comments": {"nodes": comments},
        "closed_by": (closers[-1] or None) if closers and issue["state"] == "CLOSED" else None,
    }


def replies(issue: dict[str, Any]) -> list[tuple[str, str]]:
    """The maintainers' replies as (day, text), oldest first."""
    return [
        (c["createdAt"][:10], (c["body"] or "").strip())
        for c in issue["comments"]["nodes"]
        if c["authorAssociation"] in MAINTAINER
    ]


def completed_on(issue: dict[str, Any]) -> str | None:
    """The day the maintainers closed the issue as completed, when it is closed so now."""
    done = issue["state"] == "CLOSED" and issue.get("stateReason") == "COMPLETED"
    return issue["closedAt"][:10] if done else None


def closing(issue: dict[str, Any], released: str | None = None) -> str:
    """How the issue stands, in one line: a fact from GitHub, not an agent's words."""
    if done := completed_on(issue):
        pull = issue.get("closed_by")
        by = f' by pull request #{pull["number"]} "{pull["title"]}"' if pull else ""
        return f"closed as completed on {done}{by}" + (f", released in uv {released}" if released else "")
    if issue["state"] == "CLOSED":
        return f"closed on {issue['closedAt'][:10]} ({(issue.get('stateReason') or '').lower().replace('_', ' ')})"
    return "open"


def out_of_date(issue: dict[str, Any], learning: Learning) -> str | None:
    """Why a learning no longer says how its issue stands; None when it does."""
    done, day = completed_on(issue), learning.day
    if done and done > day:
        return closing(issue)
    later = [at for at, _ in replies(issue) if at > day]
    if later:
        return f"the maintainers wrote again, last on {later[-1]}"
    read = len("\n\n---\n\n".join(text for _, text in replies(issue)))
    if read > MAINTAINER_CHARS and not learning.checked:
        return f"the crew had read only the first {MAINTAINER_CHARS} of the {read} characters the maintainers wrote"
    return None


def released_in(pull: int, merged: str) -> str | None:
    """The first uv release whose notes name the pull request."""
    names = re.compile(rf"#{pull}\b")
    found = None
    for page in range(1, 20):
        releases = rest(f"repos/{REPO}/releases?per_page=50&page={page}")
        for release in releases:
            if names.search(release["body"] or ""):
                found = release["tag_name"]
        if not releases or releases[-1]["published_at"] < merged:
            break
    return found


def evidence(issue: dict[str, Any], today: str, released: str | None) -> str:
    """Everything the reviewer writes the new learning from."""
    words = "\n\n---\n\n".join(f"[{day}] {text}" for day, text in replies(issue))
    if len(words) > WORDS_CHARS:
        words = "[...]\n" + words[-WORDS_CHARS:]
    pull = issue.get("closed_by")
    about = (
        f"\n\n---\n\nPull request #{pull['number']}, {pull['title']}:\n{(pull['body'] or '')[:PULL_CHARS]}"
        if completed_on(issue) and pull
        else ""
    )
    return (
        f"{words}{about}\n\n---\n\nThe issue on GitHub on {today}: {closing(issue, released)}.\n\n"
        "The draft above is the crew's learning so far, and it may be out of date. Write the learning as things stand "
        "now, the present state first in the resolution. State no status, promise or request that is not in these "
        "words, and leave out a reply that is about something else than the issue's main problem."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--datapack", default="dejafix-uv")
    parser.add_argument("--check", action="store_true", help="only say what is out of date; no agent runs")
    parser.add_argument(
        "--also", default="", help="issue numbers to write again in any case, separated by commas"
    )
    parser.add_argument("--only", action="store_true", help="look at the issues of --also and no others")
    parser.add_argument("--out", type=Path, help="keep the new learnings as records in this file")
    parser.add_argument("--max-runs", type=int, default=20)
    args = parser.parse_args()
    also = {int(n) for n in args.also.split(",") if n}
    datapack = loaded_datapack(args.datapack)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    today = now[:10]
    state = State(RUNS / f"refresh-{args.datapack}-{now.replace(':', '')}")
    records = []
    with Meko() as meko:
        cloud = datapack.get("where") == "cloud"
        crew = Crew(meko, datapack["datapack_id"], args.max_runs, memory=True, cloud=cloud, state=state)
        for learning in crew.collective.newest(crew.harness_ids()):
            number, filed_under = learning.reported_as, learning.issue
            if args.only and number not in also:
                continue
            issue = fetch_now(number)
            why = out_of_date(issue, learning) or ("asked for" if number in also else None)
            print(f"uv#{number}, words of {learning.day}: {why or 'still as it was'}", flush=True)
            if why and not args.check:
                records.append(rewrite(crew, issue, learning, filed_under, why, today))
    if args.out and records:
        args.out.write_text("".join(json.dumps(record) + "\n" for record in records))
    spent = sum(run["tokens"] for run in state.runs.values())
    print(f"{len(records)} learnings written again, {spent / 1000:.1f}k tokens")


def rewrite(
    crew: Crew, issue: dict[str, Any], old: Learning, filed_under: int, why: str, today: str
) -> dict[str, Any]:
    """The reviewer writes the learning again; it is saved as a further version. Returns its record."""
    number, pull = issue["number"], issue.get("closed_by") if completed_on(issue) else None
    released = released_in(pull["number"], pull["mergedAt"]) if pull and pull.get("mergedAt") else None
    draft = {"learning": KNOWN_PREFIX.sub("", old.text)}
    run = crew.review(
        ticket_text(issue), draft, evidence(issue, today, released), number, today, f"{number}-refresh"
    )
    learning = run["answer"].get("learning")
    if not learning:
        raise RuntimeError(f"uv#{number}: the reviewer wrote no learning")
    ids = crew.harness_ids()
    text = learning_text(filed_under, number, learning, today, "checked")
    days = [day for day, _ in replies(issue)] + [d for d in (completed_on(issue),) if d]
    metadata = {
        "issue": filed_under,
        "reported_as": number,
        "approved_by": "maintainer",
        "checked_at": today,
    }
    memory_id = crew.collective.save(text, metadata, ids)
    if crew.cloud:
        crew.collective.file_as_document(text, memory_id, ids)
    print(f"  {text}\n", flush=True)
    return {
        "ticket": number,
        "why": why,
        "github": closing(issue, released),
        "learning_id": memory_id,
        "learning": learning,
        "learning_filed_under": filed_under,
        "learning_answered_at": max(days),
        "learning_checked_at": today,
        "runs": [run],
    }


if __name__ == "__main__":
    main()
