"""Build the static page of the recorded runs: one HTML file with the data embedded.

First the triage command at work, on issues the crew had never seen. Then the test: the first report of a problem
against a repeat of it, the cold crew, the warm crew and the context-stuffing baseline on the same tickets, every
ticket's trace (each agent's Meko calls, reasoning and plan), which learning a repeat reused (whose answer it holds and
when the maintainers gave it), and what the crew learns from a repeat it missed.

Usage: uv run python -m dejafix.dashboard --cold results/cold.jsonl --warm results/v2-warm-local.jsonl \\
    --baseline results/baseline.jsonl --judge results/v2-judge-local.jsonl --desk results/v2-desk.jsonl \\
    --cloud results/v2-warm-cloud.jsonl --out docs/index.html
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from dejafix.judge import SYSTEMS, load_records
from dejafix.load_docs import DOCS_REF
from dejafix.memory import saved_learnings
from dejafix.numbers import cost_of, early_repeats
from dejafix.replay import all_runs
from dejafix.tickets import load_pool, load_stream

TEMPLATE = Path(__file__).with_name("dashboard.html")
ANSWER_KEYS = ("verdict", "known_issue", "evidence", "reasoning", "plan", "approved", "problems")


def run_view(run: dict[str, Any]) -> dict[str, Any]:
    """One agent run as the trace shows it: its Meko calls and what it said, without the raw reply."""
    answer = run.get("answer") or {}
    return {
        "role": run["role"],
        "tokens": run["tokens"],
        "seconds": run["seconds"],
        "cost": run["cost_usd"],
        "calls": [
            {
                "tool": c["tool"],
                "query": c.get("query"),
                "source": c.get("force_source"),
                "learnings": (c.get("found") or {}).get("learnings"),
            }
            for c in run.get("calls", [])
        ],
        "answer": {k: answer[k] for k in ANSWER_KEYS if k in answer},
    }


def system_view(record: dict[str, Any] | None, system: str) -> dict[str, Any] | None:
    if record is None:
        return None
    runs = all_runs(record)
    answer = record.get("baseline") if system == "baseline" else record.get("triage")
    view = {
        "verdict": (answer or {}).get("verdict"),
        "known_issue": (answer or {}).get("known_issue"),
        "correct": bool(record.get("correct")),
        "exact": bool(record.get("exact")),
        "tokens": sum(r["tokens"] for r in runs),
        "cost": sum(r["cost_usd"] for r in runs),
        "seconds": sum(r["seconds"] for r in runs),
        "turns": sum(r["turns"] for r in runs),
        # The ticket itself, without the later runs that kept its learning up to date.
        "own": {k: sum(r[k] for r in record["runs"]) for k in ("tokens", "seconds")},
        "meko_calls": sum(r["tool_calls"] for r in runs),
        "reply": record.get("reply"),
        "runs": [run_view(r) for r in runs],
    }
    view["learnings"] = [
        {"answered": (v["answered_at"] or "")[:10], "filed_under": v["filed_under"], "text": v["learning"]}
        for v in saved_learnings(record)
    ]
    if record.get("shortfall"):
        view["shortfall"] = {k: record["shortfall"][k] for k in ("canonical", "rank_before", "rank_after")}
    return view


def loop_view(record: dict[str, Any]) -> dict[str, Any]:
    """A repeat the crew missed on Meko Cloud: its searches before and after the maintainers' correction was learned,
    as places among the hits and as Meko's own rating (`selflearning_verify`)."""
    shortfall = record["shortfall"]
    ratings = {c["query"]: c for c in shortfall.get("selflearning", []) if c.get("logged")}
    return {
        "ticket": record["ticket"],
        "canonical": shortfall["canonical"],
        "why": record["runs"][0]["answer"].get("reasoning"),
        "searches": [
            {"query": query, "before": before, "after": after}
            | (
                {"rated": [ratings[query]["band_before"], ratings[query]["verify"]["after"]["band"]]}
                if query in ratings
                else {}
            )
            for query, before, after in zip(
                shortfall["queries"], shortfall["rank_before"], shortfall["rank_after"], strict=True
            )
        ],
    }


def cloud_view(records: dict[int, dict[str, Any]], common: list[int], early: list[int]) -> dict[str, Any]:
    """The Meko Cloud run in the few numbers the page gives of it, on the same tickets."""
    timely = [n for n in common if n not in early]
    repeats = [n for n, r in records.items() if r["stream_role"] == "repeat" and n not in early]
    every = cost_of(records, common)
    return {
        "right": f"{sum(records[n]['correct'] for n in timely)} of {len(timely)}",
        "repeats_named": f"{sum(records[n]['exact'] for n in repeats)}/{len(repeats)}",
        "tokens": every["tokens"],
        "seconds": every["seconds"],
        "repeat_tokens": cost_of(records, [n for n in repeats if n in common])["tokens"],
    }


def build(paths: dict[str, Path], meko: str, note: str, video: str) -> dict[str, Any]:
    records = {system: load_records(paths[system]) for system in SYSTEMS}
    judged = load_records(paths["judge"]) if paths.get("judge") else {}
    pool = load_pool()
    answers = {v["memory_id"]: v for r in records["warm"].values() for v in saved_learnings(r)}
    early = early_repeats(records["warm"])
    tickets = []
    for ticket in load_stream():
        number = ticket["number"]
        issue = pool[number]
        row: dict[str, Any] = {
            "number": number,
            "date": issue["createdAt"][:10],
            "title": issue["title"],
            "url": f"https://github.com/astral-sh/uv/issues/{number}",
            "role": ticket["role"],
            "expect": ticket.get("expect"),
            "systems": {s: system_view(records[s].get(number), s) for s in SYSTEMS},
            "grades": (judged.get(number) or {}).get("grades"),
        }
        # Opened before the maintainers had answered the original issue: no memory could hold the answer.
        row["early"] = number in early
        row["reused"] = [
            {"ticket": used["from_ticket"], "answered": answers[used["memory_id"]]["answered_at"][:10]}
            for used in (records["warm"].get(number) or {}).get("learnings_used", [])
        ]
        tickets.append(row)
    desk = load_records(paths["desk"]).values() if paths.get("desk") else []
    cloud = load_records(paths["cloud"])
    common = [n for n in cloud if all(n in records[system] for system in SYSTEMS)]
    return {
        "desk": [
            record | {"url": f"https://github.com/astral-sh/uv/issues/{record['ticket']}"} for record in desk
        ],
        "loops": [loop_view(record) for record in cloud.values() if record.get("shortfall")],
        "cloud": cloud_view(cloud, common, early),
        "video": video,
        "repo": "astral-sh/uv",
        "docs_ref": DOCS_REF,
        "model": "Claude Haiku 5.5 (headless Claude Code)",
        "meko": meko,
        "note": note,
        "systems": list(SYSTEMS),
        "tickets": tickets,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    for name in (*SYSTEMS, "cloud"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    for name in ("judge", "desk"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument(
        "--video", default="", help="the demo video's address, linked under the recorded runs"
    )
    parser.add_argument("--out", type=Path, default=Path("docs/index.html"))
    parser.add_argument(
        "--meko", default="Meko 1.20261116.0, local", help="where the runs' Meko ran, as shown"
    )
    parser.add_argument(
        "--note", default="", help="a sentence under the chart, e.g. where each run's Meko ran"
    )
    args = parser.parse_args()
    paths = {name: getattr(args, name) for name in (*SYSTEMS, "judge", "desk", "cloud")}
    data = build(paths, args.meko, args.note, args.video)
    # Inside <script>: "</" would end the element early; issue titles and replies are untrusted text.
    embedded = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(TEMPLATE.read_text().replace("__DATA__", embedded))
    print(f"{len(data['tickets'])} tickets -> {args.out} ({args.out.stat().st_size / 1000:.0f} kB)")


if __name__ == "__main__":
    main()
