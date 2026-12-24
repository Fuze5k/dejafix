"""The replayed tickets as they stood at a moment in time: issue text, maintainers' replies, duplicate links.

A replay of old issues must not know what came later. Everything an agent is given goes through `as_of`, which
takes an issue back to a moment: the title and body it had then, and only the comments written by then.
`timeline` puts the stream's issues and the maintainers' replies into the order in which they really happened.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from dejafix.fetch_issues import CACHE, MAINTAINER, canonical_of, named_duplicate

STREAM = CACHE.parent / "stream.json"
REPO = "astral-sh/uv"
BODY_CHARS = 4000


def load_pool(repo: str = REPO) -> dict[int, dict[str, Any]]:
    """Every cached issue by number: duplicates, their canonical issues and the distractors. The stream's
    issues carry their `history` (earlier titles and bodies), which `as_of` needs."""
    cache = json.loads((CACHE / f"{repo.replace('/', '__')}.json").read_text())
    pool = {issue["number"]: issue for issue in cache["duplicates"]}
    for source in ("canonicals", "distractors"):
        pool.update({int(number): issue for number, issue in cache[source].items()})
    for number, history in cache.get("history", {}).items():
        if int(number) in pool:
            pool[int(number)]["history"] = history
    return pool


def load_links(repo: str = REPO) -> dict[int, int]:
    """Each duplicate-closed issue's canonical issue, as its maintainer named it: the ground truth for scoring.
    The crew never sees it; what it may know at a moment is `link_as_of`."""
    cache = json.loads((CACHE / f"{repo.replace('/', '__')}.json").read_text())
    return {int(dup): canon for dup, canon in cache["links"].items() if canon}


def load_stream() -> list[dict[str, Any]]:
    return json.loads(STREAM.read_text())["tickets"]


def as_of(issue: dict[str, Any], when: str) -> dict[str, Any]:
    """The issue as it stood at `when` (GitHub's ISO time): its title and body then, the comments written by then.

    Titles matter as much as comments: uv's maintainers rename issues, so today's title can hold their later
    reading of the problem. An issue without its `history` is refused rather than shown in today's words."""
    if "history" not in issue:
        raise KeyError(
            f"uv#{issue['number']} has no title and body history: run dejafix.fetch_issues --history"
        )
    past = dict(issue)
    for name in ("title", "body"):
        versions = sorted(issue["history"][name], key=lambda v: v["at"])
        if versions:
            by_then = [v for v in versions if v["at"] <= when]
            past[name] = (by_then[-1] if by_then else versions[0])["text"]
    past["comments"] = {"nodes": [c for c in issue["comments"]["nodes"] if c["createdAt"] <= when]}
    # GitHub's duplicate events are cached without their dates, so they can't be placed in time.
    past["timelineItems"] = {"nodes": []}
    for later in ("closedAt", "state", "stateReason", "closedByPullRequestsReferences", "labels"):
        past.pop(later, None)
    return past


def ticket_text(issue: dict[str, Any]) -> str:
    """The issue as its author wrote it: what an agent sees (no comments, no labels)."""
    body = (issue["body"] or "").strip()
    if len(body) > BODY_CHARS:
        body = body[:BODY_CHARS] + "\n[...]"
    return f"uv issue #{issue['number']} ({issue['createdAt'][:10]}): {issue['title']}\n\n{body}"


def maintainer_replies(issue: dict[str, Any], until: str | None) -> list[str]:
    """What the uv maintainers had said on the issue by `until`, in order. `None` means whatever its date, among the
    first 30 comments that `fetch_issues` keeps: only the judge may ask for that, never the crew."""
    return [
        (c["body"] or "").strip()
        for c in issue["comments"]["nodes"]
        if c["authorAssociation"] in MAINTAINER and (until is None or c["createdAt"] <= until)
    ]


def closed_as_duplicate(issue: dict[str, Any]) -> str | None:
    """When the maintainers closed the issue as a duplicate, if they did."""
    return issue.get("closedAt") if issue.get("stateReason") == "DUPLICATE" else None


def link_as_of(issue: dict[str, Any], when: str, repo: str = REPO) -> int | None:
    """The issue the maintainers had named this one a duplicate of by `when`. A looser pointer ("tracked in",
    "see") counts only once they have closed the issue as a duplicate; until then it is just a reference."""
    past = as_of(issue, when)
    closed = closed_as_duplicate(issue)
    if closed is not None and closed <= when:
        return canonical_of(past, repo)
    return named_duplicate(past, repo)


def maintainer_acts(issue: dict[str, Any]) -> list[str]:
    """When the maintainers did something on the issue that the crew learns from: a reply, or closing it as a
    duplicate."""
    acts = [c["createdAt"] for c in issue["comments"]["nodes"] if c["authorAssociation"] in MAINTAINER]
    closed = closed_as_duplicate(issue)
    return sorted([*acts, closed] if closed else acts)


@dataclass(frozen=True)
class Event:
    """`opened`: an issue comes in. `replied`: its maintainers have answered (again) by `at`."""

    at: str
    kind: str
    number: int

    @property
    def key(self) -> str:
        return f"{self.at} {self.kind} {self.number}"


def timeline(numbers: list[int], pool: dict[int, dict[str, Any]]) -> list[Event]:
    """What happened to these issues, in date order.

    Replies on one issue with no new issue between them are one event, at the last of them: nobody reads the
    memory in between, so one update leaves the next issue the same memory as an update per reply. After the
    last issue opens nobody reads the memory at all, so only the first answer an issue still waits for is kept
    (its review completes the ticket's record)."""
    opened = sorted((pool[n]["createdAt"], n) for n in numbers)
    events: list[Event] = []
    answered: set[int] = set()
    for (at, number), (until, _) in zip(opened, [*opened[1:], ("9999", 0)], strict=True):
        events.append(Event(at, "opened", number))
        acts = {n: [t for t in maintainer_acts(pool[n]) if at < t <= until] for n in numbers}
        last_reply = {n: times[-1] for n, times in acts.items() if times}
        for n, reply_at in sorted(last_reply.items(), key=lambda item: item[1]):
            if until == "9999" and n in answered:
                continue
            answered.add(n)
            events.append(Event(reply_at, "replied", n))
    return events


def known_before(
    ticket: dict[str, Any], stream: list[dict[str, Any]], pool: dict[int, dict[str, Any]]
) -> str:
    """What the maintainers had written about a repeat's problem when the repeat was opened:

    - `answer`: a reply on the original issue: memory can hold the answer;
    - `link`: no reply there yet, only an earlier repeat they had pointed to it;
    - `nothing`: neither, so no memory could recognise the repeat."""
    opened = pool[ticket["number"]]["createdAt"]
    if maintainer_replies(pool[ticket["expect"]], opened):
        return "answer"
    earlier = [t["number"] for t in stream if t.get("expect") == ticket["expect"]]
    if any(link_as_of(pool[n], opened) == ticket["expect"] for n in earlier if n != ticket["number"]):
        return "link"
    return "nothing"
