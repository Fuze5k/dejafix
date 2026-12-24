# DejaFix

Support agents that never solve the same issue twice. A triage crew for open-source maintainers that shares one
[Meko](https://mekodata.ai) datapack: every issue a maintainer answers becomes a fix the next agent finds, so the next
person with that problem gets the maintainer's own answer, not another round of their time.

Built for ContextCon: Remember Everything (YugabyteDB x HackerEarth), theme 2 "Never Solve It Twice".

## Triage an issue

```sh
uv run triage https://github.com/astral-sh/uv/issues/23227
```

The command reads the issue's title and text from GitHub, searches the shared memory, says what it found and why it
took it or left it, and drafts the reply. Then you decide: approve, say what is right instead, or skip. An approved or
corrected answer becomes a learning that every agent of the datapack finds from then on. It never posts to GitHub.

We tried it on the four repeats of the learned issues that the replay below never used. It recognised three. The
fourth, uv#13632 ("Updating a package"), it answered from the docs (`results/v2-unseen.jsonl`). The video shows two of
them again, in a clean datapack and in the order they were opened (`results/v2-video.jsonl`): after uv#17107 was
approved, the next agents answered uv#23227 from that new learning as well. These runs use the memory as it is today,
so they show the command at work and are not part of the test below.

Setup, on macOS or Linux, takes a [Meko](https://github.com/yugabyte/meko) server on your machine (no account), the
[`gh` CLI](https://cli.github.com) logged in, and [Claude Code](https://docs.claude.com/en/docs/claude-code):

```sh
curl -fsSL https://mekodata.ai/install.sh | sh -s -- --no-service --non-interactive
scripts/meko-start.sh                         # starts Meko with usage stats off (Meko's and ONNX Runtime's)
uv sync
uv run python -m dejafix.load_docs --datapack dejafix-uv --learnings results/v2-warm-local.jsonl
```

The last line loads uv's docs, pinned to one commit, and the learnings our recorded replay saved. No agent runs for
it. The crew knows astral-sh/uv only.

## Results

**A correction first.** The first version of this project let maintainer replies into memory that were written after
the repeat they helped to answer: in 10 of the 21 repeats, and in all of uv#6794's, the example we showed first. The
replay now runs in the order things happened, and we ran the crew with memory and the grading again. The crew without
memory and the stuffed prompt are still the first version's runs. The old records are in git history (`3bddb35`).

The same 36 uv tickets, Claude Haiku 5.5 for every agent. Of the 20 repeats among them, 3 were opened before any
maintainer had answered the original issue. No memory could hold that answer, so "right" leaves them out:

| | Right | Repeats named exactly | Early repeats named | Tokens per ticket | Cost, 36 tickets | Time per ticket | Replies matching the maintainers |
|---|---|---|---|---|---|---|---|
| Crew without memory, local Meko | 16/33 | 0/17 | 0/3 | 47.1k | $0.30 | 26 s | 4/36 |
| **Crew with memory, local Meko** | **33/33** | **17/17** | 1/3 | **45.7k** | **$0.29** | 33 s | **17/36** |
| Crew with memory, Meko Cloud | 32/33 | 16/17 | 1/3 | 53.0k | $0.32 | 33 s | 18/36 |
| Everything in one prompt (first version's run) | 33/33 | 17/17 | 3/3 | 250.4k | $1.05 | 9 s | 18/36 |

- **Every repeat that had an answer was recognised** on the local Meko: 18 of 18 in the whole stream of 41 tickets,
  each with the exact issue the maintainers linked. The crew without memory recognised none.
- **The 3 early repeats.** uv#11027 and uv#16413 found nothing, as they would have on that day. uv#11300 was
  recognised, because nine days earlier the maintainers had answered uv#11027 with "tracked in uv#6794".
- **A repeat costs 30% fewer tokens** than for the crew without memory (47.9k to 33.7k) and half the Meko calls. Over
  all 36 tickets the saving is only 3%, because an issue memory does not know costs 27% more (46.9k to 59.8k): triage
  reads the learnings its searches return, and the reviewer writes the maintainers' answer up and keeps it up to date.
- **Replies.** On repeats of an answered issue the warm crew's reply matched what the maintainers said on 13 of 17; the
  crew without memory matched none. With the 3 early repeats that is 14 of 20, where the first version claimed 20 of
  20: its memory already held the later replies the judge compares with.
- **On Meko Cloud** the crew recognised 16 of the 18. For the two it missed, uv#16122 and uv#20907, triage's first
  search did return the right learning, in first place, and triage judged it a different problem. The maintainers' links
  corrected both (below). Its tokens are not like for like with the crew without memory: Cloud's searches return other
  chunks.
- **Everything in one prompt** is as accurate on a history this small, and faster, at 5.5 times the tokens. That row is
  the first version's run, which held later replies too (that is how it names all 3 early repeats) and was not run again:
  it costs 9M tokens. Its prompt grows by about 330 tokens with every earlier ticket and passes a 1M-token window at
  about 2,400; the crew's stays flat.

"Right": a repeat named an issue of the right duplicate cluster; a first report or an unrelated issue was not called a
known one. Replies were graded blind (shuffled per ticket) by the same model against everything the maintainers ever
said; the row shows each run's own grading pass, and the two passes gave the crew without memory 4 and 2, the stuffed
prompt 18 and 21. Costs are API prices, prompt caching and learning updates included. `uv run python -m
dejafix.numbers` counts the numbers of the replay from `results/`.

The dashboard shows each ticket with the agents' Meko calls, reasoning, plan and reply, and for every reused fix whose
answer it was and when it was given: <https://fuze5k.github.io/dejafix/> (the same page is `docs/index.html`).

## How the replay keeps time

GitHub returns an issue as it is today. The replay (`dejafix/tickets.py`, `dejafix/replay.py`) puts it back:

- It runs on dated events: an issue was opened, its maintainers answered. An answer reaches memory when it was
  written, and a second answer updates the learning.
- An issue is shown under the title and text it had at that moment, taken from GitHub's edit history. Maintainers rename
  issues, and 9 of the 41 had a different title when they were opened.
- A duplicate link counts from the moment a maintainer made it.
- The crew never sees the ground truth. Scoring happens outside it.

`uv run pytest` checks this on a small made-up history, and audits the published records: every learning a ticket was
answered from is older than the ticket. On the first version's code the leak test fails with 22 later texts in the
agents' input.

## The data

DejaFix is measured on the real issue history of [astral-sh/uv](https://github.com/astral-sh/uv). GitHub gives the
ground truth: issues the uv maintainers closed as duplicates, and the issue they pointed to. DejaFix never posts to
GitHub and never contacts the uv maintainers; it only reads public issues.

```sh
uv run python -m dejafix.fetch_issues --repo astral-sh/uv   # writes data/cache/, title and text history included
```

`data/stream.json` is the scored stream, committed, and everything below runs on it once `fetch_issues` has filled
`data/cache/`. It holds issue numbers and labels only: `first` (the first time a problem shows up), `repeat` (a
later issue a maintainer closed as a duplicate of it) and `new` (an unrelated issue the agents must not call a known
one): 41 tickets, 12 first, 21 repeat, 8 new, from 2024-02 to 2026-08. `uv run python -m dejafix.build_stream`
picks a new stream and overwrites that file; GitHub's history has moved on, so a few tickets would differ from the
recorded ones.

What this repository holds, and what it leaves on GitHub:

- `data/stream.json`: issue numbers, labels and dates.
- `results/`, one JSON line per ticket, with the agents' answers (verdict, evidence, reasoning, plan, reply), their Meko
  calls, the learnings each search returned, and token counts:
  - `v2-warm-local.jsonl` and `v2-warm-cloud.jsonl`: the crew with memory, in date order, on the local Meko and on Meko
    Cloud; `v2-judge-local.jsonl` and `v2-judge-cloud.jsonl`: the blind grades of each run;
  - `v2-unseen.jsonl`: the triage command on four issues outside the stream; `v2-video.jsonl`: the video's two runs;
  - `v2-warm-cloud.selflearning.json`: Meko Cloud's read of that datapack; `v2-postgres-queries.json`: the Postgres
    queries below and their answers;
  - `cold.jsonl` and `baseline.jsonl`: the crew without memory and the stuffed prompt, from the first version. The cold
    crew reads no earlier replies, so their dates do not touch it; both runs saw 9 issues under later titles.
- The agents' text may quote a line of an issue or of the uv docs (the longest verbatim issue quote is 99
  characters).
- Not here: issue bodies, comments and maintainer replies (`fetch_issues` reads them into `data/cache/` with your
  own `gh` login), the uv docs (`load_docs` fetches them at one pinned commit), and the raw agent logs (`runs/`),
  which contain both. Every ticket links to its issue on GitHub. uv's issues belong to their authors; uv's docs
  are under MIT or Apache-2.0 ([astral-sh/uv](https://github.com/astral-sh/uv)).

## Running the replay

```sh
uv run python -m dejafix.load_docs --datapack dejafix-uv-replay
uv run python -m dejafix.replay --datapack dejafix-uv-replay --tickets all --max-runs 170    # about 2M Haiku tokens
uv run python -m dejafix.replay --datapack dejafix-uv-replay --tickets 6794:full,11679:full --max-runs 7   # or two
```

Tickets are replayed in date order whatever order you name them in. A run that stops goes on with `--resume <its
folder in runs/>`. `--memory off` runs the same crew without shared memory; `--max-tokens` stops a batch once it has
spent that many. `dejafix.baseline` runs the same tickets without Meko, one call each with all the docs and every
earlier ticket's maintainer replies in the prompt.

Compared runs should use the same Claude Code release, since each adds its own tokens around a prompt. Ours used
2.1.326 (`DEJAFIX_CLAUDE` names another binary) and a local Meko that is not linked to Meko Cloud.

```sh
uv run python -m dejafix.judge --cold results/cold.jsonl --warm results/v2-warm-local.jsonl \
    --baseline results/baseline.jsonl --max-tokens 285000   # one blind call per ticket grades the three replies
uv run python -m dejafix.dashboard --cold results/cold.jsonl --warm results/v2-warm-local.jsonl \
    --baseline results/baseline.jsonl --judge results/v2-judge-local.jsonl   # writes docs/index.html, data inside
```

Each ticket goes through three agents, each its own `agent_id` on one datapack:

- **triage** searches the knowledge base, where uv's docs and the crew's learnings are (`context_search`), and says
  whether the issue is a known one, answered by the docs, or new;
- **solver** drafts the reply: it reuses a known fix, or researches the docs;
- **reviewer** checks the draft against the evidence. When the issue was not a known one, the uv maintainers' real
  reply on it is the human decision: the reviewer writes the learning from it, and only then the pipeline saves it
  (`memory_add`) and promotes it into the datapack's collective memory (`memory_promote`).

Meko does not let an agent change a promoted memory, so an update is a further learning under the same issue, marked
with its date, and the crew reads the newest. Nothing the crew once knew is overwritten.

**Learning from the maintainer's correction.** When the crew misses a repeat and the maintainer then closes the issue
as a duplicate of one the crew already had a learning for, the new learning is filed under that issue as another
report of it, so the next report worded like this one finds it. The triage's own searches are run again before and
after, and the record keeps where the learning ranked. In the Cloud run this happened with uv#16122: its search "system
site packages uv venv" had not found the learning of uv#2500, and found it first afterwards. The next report of that
issue, uv#16541, was recognised, and the crew answered it from both learnings.

Agents only read Meko; every write (conversations with each turn's reasoning and plan, learnings, the run report
as an artifact) is the pipeline's. Each agent is a `claude -p` run in an empty folder, with no built-in tools and only
its role's Meko tools, so its token count is the agent's own work. A run writes its records and the raw agent
logs to `runs/` (not committed).

## On Meko Cloud

The same replay also ran on Meko Cloud (Free plan) through a local Meko linked to it (Settings › Meko Cloud in Meko's web
UI), with what only Meko Cloud has:

- **Traces with their cost.** Each agent turn's tokens go onto its conversation's trace (`track_token_usage`),
  next to that turn's reasoning and plan, so Meko's Observe view shows every ticket's decision trace with its
  spend.
- **Self-learning.** After a correction (above), Meko Cloud replays the triage's logged searches against the new
  learning (`selflearning_verify`). For uv#20907 it rated one search up from "mid" to "high" and one from "low" to
  "mid"; the third did not change. After the run `selflearning_status` gives the datapack's search quality and open to-dos.
- **Postgres inside the datapack.** `dejafix.amp` builds a Postgres cluster in the datapack (AMP) and loads the
  tickets, GitHub's duplicate links, every system's outcomes and agent runs, the learnings with their dates and the
  judge's grades, then runs the queries behind the numbers above. The first version's records were loaded that way. On
  2026-12-24 Meko Cloud's MCP server no longer offered the `amp_*` tools, so the current answers
  (`results/v2-postgres-queries.json`) come from the same tables on a Postgres 18 of our own (`--postgres`). One query
  asks for learnings newer than the ticket they helped to answer: 0 of 39, and the closest is 4 days older.
- **A Cloud gap and its workaround.** On Meko Cloud a promoted memory reaches the knowledge base without a usable
  vector (its distance to any query, even its own text, is about 0.99), so `context_search` never returns it. The
  pipeline also files every approved learning as a plain-text knowledge-base document, which is embedded like the
  docs. Reported to the Meko team as [yugabyte/meko#548](https://github.com/yugabyte/meko/issues/548).

```sh
uv run python -m dejafix.load_docs --datapack dejafix-uv-v2-cloud   # while linked, a new datapack is made in Meko Cloud
uv run python -m dejafix.replay --datapack dejafix-uv-v2-cloud --tickets all --max-runs 170
uv run python -m dejafix.amp --datapack dejafix-uv-v2-cloud --replay cold=results/cold.jsonl \
    --replay warm=results/v2-warm-cloud.jsonl --replay warm_local=results/v2-warm-local.jsonl \
    --replay stuffed=results/baseline.jsonl --judge results/v2-judge-cloud.jsonl
```

The writer endpoint of the Postgres cluster accepts only the address it was built from, and its password lives
in that one process: a later run rebuilds the cluster.

**A pack to query.** `dejafix.learnings_pack` copies a run's approved learnings into a datapack of their own, one
plain-text document per learning, with a link to its issue. The crew's conversations, which quote the issues, stay out.
`dejafix-uv-learnings` is shared read-only at <https://cloud.mekodata.ai/share/o3dxj4ex9JQNVn-Kp1Dj7w>: sign in to a
free Meko Cloud account to open it, then query it from Meko's web UI or any MCP client. It holds the 22 learnings of
the first version's Cloud run, written from all of the maintainers' replies, whatever their date: a good source on
uv's known issues, not a record of the replay above.

## Limits

- One repository and 41 tickets. On a history this small, one prompt with everything in it works as well.
- The judge is the same model as the crew. The order is blind and shuffled; the duplicate links are GitHub's own.
- The docs are today's (one pinned commit), not the docs as they were when each issue was opened. Every system gets the
  same docs, but a docs answer can be newer than the issue. The model may also have read uv's issues in training.
- The replay reads the first 30 comments of an issue; later ones never reach memory.
- The reviewer's verdict on a draft is recorded and shown but does not block or rewrite it. In the local run it
  approved 3 of the 19 drafts for recognised issues.
- The local run stopped once on a fault in our own code (Meko's list tool returns the newest 20 memories, so an older
  learning looked missing). We fixed it and went on from the saved state, with the same learnings in a new datapack.
- On Meko Cloud 4 of the 124 searches returned more text than Claude Code shows an agent, so those agents saw a part of
  it or an error. The three tickets concerned came out right.
- The crew triages and answers. It does not write patches.

## Licence

MIT, see `LICENSE`. The uv issues and docs the runs read are not part of this repository.
