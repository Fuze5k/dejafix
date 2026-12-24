"""Fetch a repository's duplicate-closed issues and their canonical issues into data/cache.

Ground truth comes from the maintainers themselves: the issue number a maintainer named in a
"Duplicate of #N" style comment, or GitHub's marked-as-duplicate event when it points elsewhere.

Usage: uv run python -m dejafix.fetch_issues --repo astral-sh/uv
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from dejafix.github import graphql

MAINTAINER = {"OWNER", "MEMBER", "COLLABORATOR"}
CACHE = Path(__file__).resolve().parent.parent / "data" / "cache"

ISSUE_FIELDS = """
  number title body url createdAt closedAt state stateReason
  author { login }
  authorAssociation
  labels(first: 10) { nodes { name } }
  comments(first: 30) { nodes { authorAssociation author { login } body createdAt } }
  timelineItems(itemTypes: [MARKED_AS_DUPLICATE_EVENT], first: 3) {
    nodes { ... on MarkedAsDuplicateEvent { canonical { ... on Issue { number } } } }
  }
  closedByPullRequestsReferences(first: 3, includeClosedPrs: false) { nodes { number title mergedAt } }
"""

SEARCH = f"""
query($q: String!, $after: String) {{
  search(query: $q, type: ISSUE, first: 25, after: $after) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{ ... on Issue {{ {ISSUE_FIELDS} }} }}
  }}
}}"""


def search_all(query: str, limit: int) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    after = ""
    while len(issues) < limit:
        variables: dict[str, Any] = {"q": query}
        if after:
            variables["after"] = after
        page = graphql(SEARCH, **variables)["search"]
        issues += [n for n in page["nodes"] if n]
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    return issues[:limit]


def fetch_by_number(owner: str, name: str, numbers: list[int]) -> dict[int, dict[str, Any]]:
    """Fetch issues by number in batches; pull requests and missing numbers come back absent."""
    found: dict[int, dict[str, Any]] = {}
    for start in range(0, len(numbers), 20):
        batch = numbers[start : start + 20]
        aliases = "\n".join(
            f"i{n}: issueOrPullRequest(number: {n}) {{ __typename ... on Issue {{ {ISSUE_FIELDS} }} }}"
            for n in batch
        )
        query = f'query {{ repository(owner: "{owner}", name: "{name}") {{ {aliases} }} }}'
        repo = graphql(query)["repository"]
        for n in batch:
            node = repo.get(f"i{n}")
            if node and node.get("__typename") == "Issue":
                found[n] = node
    return found


def _named(issue: dict[str, Any], repo: str, pattern: str) -> int | None:
    """The first other issue a maintainer's comment names after `pattern`."""
    ref = rf"(?:https://github\.com/{re.escape(repo)}/issues/|#)(\d+)"
    regex = re.compile(pattern + ref, re.IGNORECASE)
    for comment in issue["comments"]["nodes"]:
        if comment["authorAssociation"] not in MAINTAINER:
            continue
        for match in regex.finditer(comment["body"] or ""):
            number = int(match.group(1))
            if number != issue["number"]:
                return number
    return None


def named_duplicate(issue: dict[str, Any], repo: str) -> int | None:
    """The issue a maintainer said in so many words this one is a duplicate of."""
    return _named(issue, repo, r"duplicate\s+of:?\s+")


def canonical_of(issue: dict[str, Any], repo: str) -> int | None:
    """The issue a maintainer said this one duplicates, or None when nobody said so clearly. For an issue closed
    as a duplicate: there a looser pointer ("tracked in", "see") names the original too."""
    pointer = r"(?:duplicate|dupe|tracked|tracking|covered|same as|same issue|see|similar to)[^\n]{0,40}?"
    named = named_duplicate(issue, repo) or _named(issue, repo, pointer)
    if named:
        return named
    for event in issue["timelineItems"]["nodes"]:
        number = (event.get("canonical") or {}).get("number")
        if number and number != issue["number"]:
            return number
    return None


HISTORY_FIELDS = """
  number title createdAt
  userContentEdits(first: 50) { nodes { editedAt diff } }
  timelineItems(itemTypes: [RENAMED_TITLE_EVENT], first: 50) {
    nodes { ... on RenamedTitleEvent { createdAt previousTitle currentTitle } }
  }
"""


def fetch_history(owner: str, name: str, numbers: list[int]) -> dict[int, dict[str, list[dict[str, str]]]]:
    """Every title and body these issues have had, with the time each one appeared: a replay shows an issue as
    it read then, not under the title a maintainer gave it a year later. GitHub's `diff` of an edit is the whole
    text after it; an issue never edited has none, and its body stands."""
    history: dict[int, dict[str, list[dict[str, str]]]] = {}
    for start in range(0, len(numbers), 10):
        batch = numbers[start : start + 10]
        aliases = "\n".join(f"i{n}: issue(number: {n}) {{ {HISTORY_FIELDS} }}" for n in batch)
        repo = graphql(f'query {{ repository(owner: "{owner}", name: "{name}") {{ {aliases} }} }}')[
            "repository"
        ]
        for n in batch:
            issue = repo[f"i{n}"]
            renames = sorted(issue["timelineItems"]["nodes"], key=lambda e: e["createdAt"])
            first = renames[0]["previousTitle"] if renames else issue["title"]
            history[n] = {
                "title": [{"at": issue["createdAt"], "text": first}]
                + [{"at": e["createdAt"], "text": e["currentTitle"]} for e in renames],
                "body": sorted(
                    (
                        {"at": e["editedAt"], "text": e["diff"]}
                        for e in issue["userContentEdits"]["nodes"]
                        if e["diff"] is not None
                    ),
                    key=lambda v: v["at"],
                ),
            }
    return history


def add_history(cache_file: Path, owner: str, name: str, stream: dict[str, Any]) -> int:
    """Add the title and body history of the committed stream's tickets to an existing cache."""
    cache = json.loads(cache_file.read_text())
    cache["history"] = fetch_history(owner, name, [t["number"] for t in stream["tickets"]])
    cache_file.write_text(json.dumps(cache, indent=1))
    return len(cache["history"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default="astral-sh/uv")
    parser.add_argument("--limit", type=int, default=400)
    parser.add_argument(
        "--history", action="store_true", help="only add the stream's title and body history to the cache"
    )
    args = parser.parse_args()
    owner, name = args.repo.split("/")
    out = CACHE / f"{owner}__{name}.json"
    stream = CACHE.parent / "stream.json"
    replayed = json.loads(stream.read_text()) if stream.exists() else {}
    if args.history:
        print(f"title and body history of {add_history(out, owner, name, replayed)} issues -> {out}")
        return

    duplicates = search_all(f"repo:{args.repo} is:issue is:closed reason:duplicate", args.limit)
    links = {d["number"]: canonical_of(d, args.repo) for d in duplicates}
    wanted = sorted({c for c in links.values() if c} - {d["number"] for d in duplicates})
    canonicals = fetch_by_number(owner, name, wanted)
    # A canonical may itself be a duplicate-closed issue we already have.
    canonicals.update({d["number"]: d for d in duplicates if d["number"] in set(links.values())})
    # The rest of the committed stream (its unrelated tickets are neither duplicates nor canonicals), so
    # data/stream.json runs from a fresh clone without picking a new stream.
    distractors: dict[int, dict[str, Any]] = {}
    if replayed.get("repo") == args.repo:
        have = {d["number"] for d in duplicates} | set(canonicals)
        distractors = fetch_by_number(
            owner, name, [t["number"] for t in replayed["tickets"] if t["number"] not in have]
        )

    CACHE.mkdir(parents=True, exist_ok=True)
    cache = {
        "repo": args.repo,
        "duplicates": duplicates,
        "links": links,
        "canonicals": canonicals,
        "distractors": distractors,
    }
    out.write_text(json.dumps(cache, indent=1))
    if replayed.get("repo") == args.repo:
        add_history(out, owner, name, replayed)
    resolved = sum(1 for c in links.values() if c and c in canonicals)
    print(f"{len(duplicates)} duplicates, {resolved} with a canonical issue fetched -> {out}")


if __name__ == "__main__":
    main()
