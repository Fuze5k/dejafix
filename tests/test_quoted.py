"""The numbers in the README and on the page are the records' own."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from dejafix.judge import load_records
from dejafix.numbers import RESULTS, cost_of, early_repeats

ROOT = RESULTS.parent
SYSTEMS = {
    "Crew without memory, local Meko (first version's run)": ("cold.jsonl", "cold", "v2-judge-local.jsonl"),
    "**Crew with memory, local Meko**": ("v2-warm-local.jsonl", "warm", "v2-judge-local.jsonl"),
    "Crew with memory, Meko Cloud": ("v2-warm-cloud.jsonl", "warm", "v2-judge-cloud.jsonl"),
    "Everything in one prompt (first version's run)": ("baseline.jsonl", "baseline", "v2-judge-local.jsonl"),
}


@pytest.fixture(scope="module")
def readme() -> str:
    return " ".join((ROOT / "README.md").read_text().split())


@pytest.fixture(scope="module")
def runs() -> dict[str, dict[int, dict[str, Any]]]:
    return {name: load_records(RESULTS / file) for name, (file, _, _) in SYSTEMS.items()}


@pytest.fixture(scope="module")
def groups(runs: dict[str, dict[int, dict[str, Any]]]) -> dict[str, list[int]]:
    cold, warm = (runs[name] for name in list(SYSTEMS)[:2])
    early = early_repeats(warm)
    common = [n for n in cold if all(n in records for records in runs.values())]
    role = {n: warm[n]["stream_role"] for n in common}
    return {
        "common": common,
        "early": early,
        "timely": [n for n in common if n not in early],
        "repeat": [n for n in common if role[n] == "repeat" and n not in early],
        "first": [n for n in common if role[n] == "first"],
        "other": [n for n in common if role[n] != "repeat"],
    }


def test_the_results_table(readme: str, runs: Any, groups: dict[str, list[int]]) -> None:
    for name, (_, system, judge) in SYSTEMS.items():
        records, cost = runs[name], cost_of(runs[name], groups["common"])
        right = sum(bool(records[n]["correct"]) for n in groups["timely"])
        exact = sum(bool(records[n].get("exact")) for n in groups["repeat"])
        early = sum(bool(records[n]["correct"]) for n in groups["early"])
        grades = load_records(RESULTS / judge)
        match = sum(r["grades"][system]["resolution"] == "match" for r in grades.values())
        row = (
            f"| {name} | {right}/33 | {exact}/17 | {early}/3 | {cost['tokens'] / 1000:.1f}k | "
            f"{cost['seconds']:.0f} s | ${cost['usd']:.2f} | {match}/36 |"
        )
        assert row.replace("*", "") in readme.replace("*", ""), row


def test_the_first_time_against_a_repeat(readme: str, runs: Any, groups: dict[str, list[int]]) -> None:
    cold, warm = (runs[name] for name in list(SYSTEMS)[:2])
    for label, records, group in (
        ("First time", warm, "first"),
        ("Repeat", warm, "repeat"),
        ("The same repeats without memory", cold, "repeat"),
    ):
        cost = cost_of(records, groups[group])
        row = (
            f"| {label} | {cost['tokens'] / 1000:.1f}k | {cost['seconds']:.0f} s | {cost['calls']:.1f} | "
            f"{cost['turns']:.1f} |"
        )
        assert row in readme.replace("*", ""), row
    bare = cost_of(warm, groups["first"], updates=False)
    assert f"it is {bare['tokens'] / 1000:.1f}k tokens and {bare['seconds']:.0f} s" in readme


def test_what_memory_saves_and_what_it_costs(readme: str, runs: Any, groups: dict[str, list[int]]) -> None:
    cold, local, cloud, prompt = runs.values()

    def change(records: Any, group: str) -> int:
        now, before = (cost_of(r, groups[group])["tokens"] for r in (records, cold))
        return round((now / before - 1) * 100)

    assert (change(local, "repeat"), change(local, "common"), change(local, "other")) == (-30, -3, 27)
    assert (change(cloud, "repeat"), change(cloud, "common")) == (-10, 13)
    for words in (
        "30% fewer tokens",
        "only 3% of the tokens",
        "costs 27% more",
        "10% fewer tokens",
        "13% more",
    ):
        assert words in readme, words
    ours, theirs = (cost_of(r, groups["common"]) for r in (local, prompt))
    assert f"{theirs['tokens'] / ours['tokens']:.1f} times the tokens" in readme
    assert f"{theirs['usd'] / ours['usd']:.1f} times the cost" in readme
    twice = [n for n in groups["common"] if prompt[n]["runs"][0]["turns"] > 2]
    assert f"{len(twice)} of its 36 calls" in readme
    rest = cost_of(prompt, [n for n in groups["common"] if n not in twice])
    assert f"without them it is {rest['tokens'] / ours['tokens']:.1f} times" in readme


def test_why_the_crew_with_memory_costs_more(readme: str, runs: Any, groups: dict[str, list[int]]) -> None:
    """Later updates and two repeated answers, not the writing of learnings: the crew without memory does that too."""
    cold, warm = (runs[name] for name in list(SYSTEMS)[:2])
    reviewers = {n: next(r for r in record["runs"] if r["role"] == "reviewer") for n, record in cold.items()}
    assert all(r["answer"]["learning"] for r in reviewers.values())
    thrown_away = [reviewers[n] for n in groups["repeat"]]
    tokens, seconds = (sum(r[k] for r in thrown_away) / 17 for k in ("tokens", "seconds"))
    assert f"{tokens / 1000:.1f}k of the 47.9k tokens and {seconds:.0f} of the 26 s" in readme

    def updates(group: str, key: str) -> float:
        own, every = (cost_of(warm, groups[group], updates=u)[key] for u in (False, True))
        return every - own

    assert f"{updates('common', 'seconds'):.1f} s of the difference are later runs" in readme
    dearer = cost_of(warm, groups["other"])["tokens"] - cost_of(cold, groups["other"])["tokens"]
    assert f"{updates('other', 'tokens') / 1000:.1f}k of these {dearer / 1000:.1f}k tokens" in readme
    repeated = [n for n in groups["other"] if warm[n]["runs"][0]["turns"] > 4]
    assert repeated == [1910, 14308]
    rest = [n for n in groups["other"] if n not in repeated]
    share = cost_of(warm, rest)["tokens"] / cost_of(cold, rest)["tokens"] - 1
    assert f"Without these two tickets it is {share * 100:.0f}%" in readme


def test_one_learning_decides_uv_11300(runs: Any) -> None:
    cold, warm = (runs[name] for name in list(SYSTEMS)[:2])
    assert [c["found"]["learnings"] for c in warm[11027]["runs"][0]["calls"]] == [[], []]
    found = [h for c in warm[11300]["runs"][0]["calls"] for h in c["found"]["learnings"]]
    assert [(h["issue"], h["reported_as"], h["place"]) for h in found] == [(6794, 11027, 1)]
    assert "6794" in warm[11300]["reply"] and "6794" not in cold[11300]["reply"]


def test_no_reply_to_a_duplicate_leaves_it_open() -> None:
    for line in (RESULTS / "v2-desk.jsonl").read_text().splitlines():
        record = json.loads(line)
        reply = record["drafts"][-1]["reply"].lower()
        for words in ("leaving this open", "a maintainer needs", "for a maintainer to"):
            assert words not in reply, record["ticket"]


def test_the_page_holds_the_records_and_nothing_private() -> None:
    page = (ROOT / "docs/index.html").read_text()
    found = re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.DOTALL)
    assert found
    data = json.loads(found[1].replace("<\\/", "</"))
    desk = [json.loads(line) for line in (RESULTS / "v2-desk.jsonl").read_text().splitlines()]
    assert [{k: v for k, v in r.items() if k != "url"} for r in data["desk"]] == desk
    assert {loop["ticket"] for loop in data["loops"]} == {16122, 20907}
    for file in (*RESULTS.glob("*"), ROOT / "docs/index.html", ROOT / "README.md"):
        assert "/Users/" not in file.read_text(), file


def test_the_crew_named_the_maintainers_issue_on_all_four_unseen_issues() -> None:
    cache = {13632: 6794, 17107: 1910, 18063: 6794, 23227: 1910}  # the originals named on GitHub
    for line in (RESULTS / "v2-desk.jsonl").read_text().splitlines():
        record = json.loads(line)
        assert record["known_issue"] == cache[record["ticket"]]
        assert f"closed as a duplicate of uv#{cache[record['ticket']]}" in record["on_github"]
