"""Every number the README quotes, counted from the recorded runs.

    uv run python -m dejafix.numbers

Three repeats were opened before the uv maintainers had answered the original issue. No memory could hold that
answer, so they are left out of "right" and listed on their own.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from dejafix.judge import load_records
from dejafix.memory import saved_learnings
from dejafix.replay import all_runs

RESULTS = Path(__file__).resolve().parent.parent / "results"
RUNS = {
    "cold": "cold.jsonl",
    "warm, local Meko": "v2-warm-local.jsonl",
    "warm, Meko Cloud": "v2-warm-cloud.jsonl",
    "stuffed prompt (first version)": "baseline.jsonl",
}
JUDGED = {
    "warm, local Meko": ("v2-judge-local.jsonl", "warm"),
    "warm, Meko Cloud": ("v2-judge-cloud.jsonl", "warm"),
}

Records = dict[int, dict[str, Any]]


def early_repeats(warm: Records) -> list[int]:
    """The repeats opened before the maintainers had answered the original issue."""
    return [n for n, r in warm.items() if r.get("memory_could_hold", "answer") != "answer"]


def late_learnings(warm: Records) -> list[tuple[int, str]]:
    """The learnings a ticket was answered from that were written from words later than its opening. The replay
    is honest only when this is empty."""
    answered = {v["memory_id"]: v["answered_at"] for r in warm.values() for v in saved_learnings(r)}
    return [
        (number, used["memory_id"])
        for number, record in warm.items()
        for used in record.get("learnings_used", [])
        if not (answered.get(used["memory_id"]) and answered[used["memory_id"]] < record["opened_at"])
    ]


def mean(values: Iterable[float]) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def cost_of(records: Records, numbers: list[int]) -> dict[str, float]:
    """What the tickets cost on average, the later updates of their learnings included; the cost is a total."""
    runs = {n: all_runs(records[n]) for n in numbers}
    return {
        "tokens": mean(sum(r["tokens"] for r in rs) for rs in runs.values()),
        "seconds": mean(sum(r["seconds"] for r in rs) for rs in runs.values()),
        "calls": mean(sum(r["tool_calls"] for r in rs) for rs in runs.values()),
        "usd": sum(r["cost_usd"] for rs in runs.values() for r in rs),
    }


def table(systems: dict[str, Records], early: list[int]) -> list[str]:
    common = [n for n in next(iter(systems.values())) if all(n in records for records in systems.values())]
    timely = [n for n in common if n not in early]
    any_records = next(iter(systems.values()))
    repeats = [n for n in timely if any_records[n]["stream_role"] == "repeat"]
    others = [n for n in timely if n not in repeats]
    lines = [
        (
            f"{len(common)} tickets every system has: {len(timely)} it could get right ({len(repeats)} repeats of an "
            f"answered issue), {len(common) - len(timely)} early repeats {[n for n in common if n in early]}"
        )
    ]
    for name, records in systems.items():
        cost, per_repeat = cost_of(records, common), cost_of(records, repeats)
        right = sum(bool(records[n]["correct"]) for n in timely)
        exact = sum(bool(records[n].get("exact")) for n in repeats)
        found = [n for n in common if n in early and records[n]["correct"]]
        lines.append(
            f"  {name}: right {right}/{len(timely)}, repeats exact {exact}/{len(repeats)}, early ones named "
            f"{found}; {cost['tokens'] / 1000:.1f}k tokens and {cost['seconds']:.0f} s a ticket, "
            f"${cost['usd']:.2f} in all, {cost['calls']:.1f} Meko calls; a repeat {per_repeat['tokens'] / 1000:.1f}k "
            f"tokens, {per_repeat['calls']:.1f} calls; any other issue "
            f"{cost_of(records, others)['tokens'] / 1000:.1f}k tokens"
        )
    return lines


def grades(judge: Records, early: list[int], systems: tuple[str, ...]) -> list[str]:
    lines = []
    groups = {
        "all": list(judge),
        "repeats of an answered issue": [
            n for n, r in judge.items() if r["stream_role"] == "repeat" and n not in early
        ],
        "early repeats": [n for n in judge if n in early],
    }
    for label, numbers in groups.items():
        for system in systems:
            graded = [judge[n]["grades"][system] for n in numbers]
            count = {k: sum(g["resolution"] == k for g in graded) for k in ("match", "partial", "miss")}
            wrong = sum(g["wrong_claim"] for g in graded)
            lines.append(f"  {label}, {system}: {count} of {len(graded)}, wrong claims {wrong}")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--results", type=Path, default=RESULTS)
    args = parser.parse_args()
    systems = {
        name: load_records(args.results / file)
        for name, file in RUNS.items()
        if (args.results / file).exists()
    }
    warm = {name: records for name, records in systems.items() if name.startswith("warm")}
    early = early_repeats(next(iter(warm.values())))
    print("\n".join(table(systems, early)))
    for name, records in warm.items():
        repeats = {n: r for n, r in records.items() if r["stream_role"] == "repeat"}
        timely = [r for n, r in repeats.items() if n not in early]
        others = [r for r in records.values() if r["stream_role"] != "repeat"]
        updates = [u["run"] for r in records.values() for u in r.get("updates", [])]
        runs = [run for r in records.values() for run in all_runs(r)]
        print(f"\n{name}, all {len(records)} tickets")
        print(
            f"  repeats of an answered issue recognised: {sum(r['correct'] for r in timely)}/{len(timely)}, exact "
            f"{sum(r['exact'] for r in timely)}; missed {[r['ticket'] for r in timely if not r['correct']]}"
        )
        for number in early:
            r = repeats[number]
            sources = [u["from_ticket"] for u in r["learnings_used"]]
            print(
                f"  uv#{number}, opened early (memory could hold: {r['memory_could_hold']}): "
                f"{r['triage']['verdict']} {r['triage']['known_issue'] or ''} from {sources}"
            )
        print(f"  other issues not called known: {sum(r['correct'] for r in others)}/{len(others)}")
        print(
            f"  {len(runs)} agent runs, {sum(r['tokens'] for r in runs) / 1e6:.2f}M tokens, "
            f"${sum(r['cost_usd'] for r in runs):.3f}; of them {len(updates)} learning updates, "
            f"{sum(r['tokens'] for r in updates) / 1000:.0f}k tokens"
        )
        print(f"  learnings used that were written later than the ticket: {late_learnings(records)}")
        searches = [c for r in runs for c in r["calls"] if c["tool"] == "context_search"]
        sources = {json.dumps(c.get("force_source")) for c in searches}
        print(f"  {len(searches)} context_search calls, sources asked for: {sorted(sources)}")
        if name in JUDGED and (args.results / JUDGED[name][0]).exists():
            judge = load_records(args.results / JUDGED[name][0])
            print("  blind grades against everything the maintainers said:")
            print("\n".join(f"  {line}" for line in grades(judge, early, ("cold", "warm", "baseline"))))


if __name__ == "__main__":
    main()
