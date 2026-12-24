# DejaFix

Support agents that never solve the same issue twice. A triage crew for open-source maintainers that shares one
[Meko](https://mekodata.ai) datapack: every issue a maintainer answers becomes a learning the next agent finds, so the
next person with that problem gets a reply based on what the maintainer said, not another round of their time.

Built for ContextCon: Remember Everything (YugabyteDB x HackerEarth), theme 2 "Never Solve It Twice". The crew works on
the issues of [astral-sh/uv](https://github.com/astral-sh/uv), the Python package manager, whose maintainers have closed
281 issues as duplicates (November 2026). Recorded runs to look at: <https://fuze5k.github.io/dejafix/>.

## Setup

Run on macOS; Linux should work the same way but was not tried. You need [`uv`](https://docs.astral.sh/uv/getting-started/installation/), the
[`gh` CLI](https://cli.github.com) logged in, and [Claude Code](https://docs.claude.com/en/docs/claude-code) signed in.
[Meko](https://github.com/yugabyte/meko) runs on your machine and needs no account:

```sh
git clone https://github.com/Fuze5k/dejafix && cd dejafix
curl -fsSL https://mekodata.ai/install.sh | sh -s -- --no-service --non-interactive   # puts meko into ~/.local/bin
scripts/meko-start.sh                         # starts Meko with usage stats off (Meko's and ONNX Runtime's)
uv sync
uv run python -m dejafix.load_docs --datapack dejafix-uv \
    --learnings results/v2-warm-local.jsonl results/v2-refresh.jsonl
```

`~/.local/bin` does not have to be on your PATH: the scripts look there. The last command loads uv's docs, pinned to one
commit, and the crew's 22 learnings; it takes two to three minutes and runs no agents.

## Triage an issue

```sh
uv run triage https://github.com/astral-sh/uv/issues/23227
```

The command reads the issue's title and text from GitHub, searches the shared memory, says what it found and why it
took it or left it, drafts the reply, and lets the reviewer agent object. Then you decide:

- **y**: approve the reply;
- **r**: have it written again with the reviewer's points, when it has any;
- **n**: say what is right instead, in your words;
- **s**: skip, and nothing is learned.

An approved or corrected answer becomes a learning that every agent of the datapack finds from then on. After your
decision the command also prints what the maintainers did with the issue on GitHub, if they did; the crew is never shown
that. It never posts to GitHub. One issue takes 4 to 6 short runs of Claude Haiku 5.5, about 40k tokens. A triage that
stopped halfway goes on with `--resume runs/<its folder>` and does not repeat the runs it has finished.

**On issues it had never seen.** The uv maintainers closed four more issues as duplicates of an issue the crew had
learned; the test below does not use them. We ran the command on all four, one after another in one datapack
(`results/v2-desk.jsonl`): it named the issue the maintainers had named all four times. In an earlier trial, on the
test's own memory, it recognised three and answered the fourth, uv#13632, from the docs (`results/v2-unseen.jsonl`).
In the recorded session the maintainer's part was typed by a script, not by a person: one draft was corrected with what
the uv maintainers had replied, one was sent back for a redraft, three replies were approved. One run, uv#17107, took
114k tokens, because an agent's first answer broke its format and the CLI's retries failed too, so it ran again.

Three of the replies in that record are second versions. The first ones, which our script had approved, told the user that
the issue stays open (uv#17107, uv#23227) or that a maintainer must still confirm its status (uv#18063); a maintainer
closes such an issue. The command now tells the solver and the reviewer that a known issue is closed as a duplicate, and
we resumed the three triages with that, about 40 minutes later, in a fresh datapack with the same learnings: the searches,
the verdicts and uv#18063's first draft are the session's own, the replies and what was learned from them are new
(`resumed_at`). The first versions are in git history (`53eb5ec`).

None of these four needed what was learned from another one of them. Triage did find what had just been learned from
uv#13632 and uv#17107, but the earlier trial had recognised uv#18063 and uv#23227 without it. For a case where one new
learning decides, see uv#11027 and uv#11300 [below](#results).

**Is a learning still true?** The learnings from the test end where the maintainers' words of that time end. Since then
four of the twelve original issues have been closed as completed (uv#1495, uv#4422, uv#5107, uv#10008). So

```sh
uv run python -m dejafix.refresh --datapack dejafix-uv --check    # what is out of date; without --check it is rewritten
```

asks GitHub about every issue the crew learned from. Where the issue was completed after the learning, where the
maintainers wrote more, or where the crew had read only a part of their words, the reviewer agent writes the learning
again from all their replies and the pull request that closed the issue, marked with the day of the check. The setup
above loads the 11 learnings we wrote again that way on 2026-12-24 (`results/v2-refresh.jsonl`; two of them, uv#1910 and
uv#17041, by our choice, because they gave a status no maintainer had written or one that was over). The replay never
reads them. If a known issue is completed after that, `triage` says so and tells the solver.

## Results

The first report of a problem against a repeat of it, per ticket, for the crew with memory on a local Meko: 12 first
reports, and 17 repeats of an issue the maintainers had already answered:

| | Tokens | Time | Meko calls | Model turns |
|---|---|---|---|---|
| First time | 62.4k | 45 s | 3.6 | 12.9 |
| **Repeat** | **33.7k** | **25 s** | **1.9** | **8.4** |
| The same repeats without memory | 47.9k | 26 s | 4.1 | 10.1 |

The first time includes writing the maintainers' answer down as a learning, and updating it when they answered again;
without the updates it is 54.0k tokens and 30 s. Against the crew without memory (the first version's run, see below) a repeat costs 30% fewer tokens and half
the Meko calls, in the same time. Both crews run three agents. Without memory the reviewer also reads the maintainers'
answer and writes a learning, on every ticket, and the learning is thrown away: 5.6k of the 47.9k tokens and 9 of the 26 s.

All 36 tickets that every system ran, Claude Haiku 5.5 for every agent. Of the 20 repeats among them, 3 were opened
before any maintainer had answered the original issue, so "right" leaves them out:

| | Right | Repeats named exactly | Early repeats named | Tokens per ticket | Time per ticket | Cost, 36 tickets | Replies matching the maintainers |
|---|---|---|---|---|---|---|---|
| Crew without memory, local Meko (first version's run) | 16/33 | 0/17 | 0/3 | 47.1k | 26 s | $0.30 | 4/36 |
| **Crew with memory, local Meko** | **33/33** | **17/17** | 1/3 | **45.7k** | 33 s | **$0.29** | **17/36** |
| Crew with memory, Meko Cloud | 32/33 | 16/17 | 1/3 | 53.0k | 33 s | $0.32 | 18/36 |
| Everything in one prompt (first version's run) | 33/33 | 17/17 | 3/3 | 250.4k | 9 s | $1.05 | 18/36 |

- **Every repeat that had an answer was recognised** on the local Meko: 18 of 18 in the whole stream of 41 tickets,
  each with the exact issue the maintainers linked. The crew without memory has no way to name an earlier issue: its 0
  is by design, and it stands for what the same work costs from scratch.
- **Over all 36 tickets memory saves only 3% of the tokens on the local Meko, and the crew with memory is slower**, 33 s
  a ticket against 26 s. 5.7 s of the difference are later runs, which write a learning again when the maintainers answer
  again. An issue memory does not know costs 27% more (46.9k to 59.8k tokens). 7.4k of these 12.9k tokens are the same later
  runs; the rest comes from two triage runs that had to repeat an answer that broke its format (uv#1910, uv#14308). Without
  these two tickets it is 19%.
- **On Meko Cloud it costs more.** A repeat takes 10% fewer tokens than without memory (43.3k), and all 36 tickets 13%
  more (53.0k). Cloud's searches return other and longer passages, so triage and solver read more than on the local Meko:
  these rows are not like for like. The crew recognised 16 of the 18. For the two it missed, uv#16122 and uv#20907, triage's first search did return
  the right learning, in first place, and triage judged it a different problem. The maintainers' links corrected both
  (below).
- **The 3 early repeats, and one learning that decides.** uv#11027 and uv#16413 found nothing, as they would have on that
  day. On uv#11027 a maintainer then answered "tracked in uv#6794", and the crew learned it. Nine days later another triage
  run got uv#11300. Its searches returned one learning, that one, and it named uv#6794. The reply was graded a match. The
  crew without memory answered the same issue from the docs and never says that it is tracked: graded a miss, and
  "partial" in the Cloud run's pass.
- **Replies.** On repeats of an answered issue the reply of the crew with memory matched what the maintainers said on 13 of
  17 (15 on Meko Cloud), without memory on none. With the 3 early repeats that is 14 of 20, where the first version
  claimed 20 of 20: its memory already held the later replies the judge compares with.
- **Everything in one prompt** is as accurate on a history this small, and faster, at 5.5 times the tokens and 3.6 times
  the cost. 6 of its 36 calls took a third turn, which sends the prompt again; without them it is 4.7 times. That row held
  later replies too (that is how it names all 3 early repeats) and was not run again: it costs 9M tokens. Its prompt
  grows by about 330 tokens with every earlier ticket and passes a 1M-token window at about 2,400. The crew's prompt
  holds a limited number of search hits, so we expect it to stay about the same size; 41 tickets do not prove that.

**A correction.** The first version of this project let maintainer replies into memory that were written after the
repeat they helped to answer: in 10 of the 21 repeats, and in all of uv#6794's, the example we showed first. The replay
now runs in the order things happened, and we ran the crew with memory and the grading again. The crew without memory and
the one prompt are still the first version's runs. The old records are in git history (`3bddb35`).

"Right": a repeat named an issue of the right duplicate cluster; a first report or an unrelated issue was not called a
known one. Replies were graded blind (shuffled per ticket) by the same model against the maintainers' replies among the
first 30 comments of the issue and of the one it duplicates, whatever their date. A reply that names a feature shipped
later counts as not matching, even if it is right today: the docs are today's, and the crew without memory recommends
such a feature on 4 of the 17 repeats. Each row shows its own grading pass; the pass of the Cloud run gave the crew
without memory 2 instead of 4, and the one prompt 21 instead of 18. Costs are API prices, prompt caching and learning
updates included; times are the agents' own, one after another. `uv run python -m dejafix.numbers` counts these numbers
from `results/`.

The page shows the four unseen issues, then each ticket of the test with the agents' Meko calls, reasoning, plan and reply,
and for every reused learning whose answer it was and when it was given: <https://fuze5k.github.io/dejafix/> (the same
page is `docs/index.html`).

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
  calls, the learnings each search returned with the issue each was written from (`reported_as`), and token counts:
  - `v2-warm-local.jsonl` and `v2-warm-cloud.jsonl`: the crew with memory, in date order, on the local Meko and on Meko
    Cloud; `v2-judge-local.jsonl` and `v2-judge-cloud.jsonl`: the blind grades of each run;
  - `v2-desk.jsonl`: the triage command on four issues outside the stream, two of them in the video, three with a reply
    written again (`resumed_at`); `v2-unseen.jsonl`: an earlier trial on the same four;
  - `v2-refresh.jsonl`: the learnings brought up to date with GitHub;
  - `v2-warm-cloud.selflearning.json`: Meko Cloud's read of that datapack; `v2-postgres-queries.json`: the Postgres
    queries below and their answers;
  - `cold.jsonl` and `baseline.jsonl`: the crew without memory and the stuffed prompt, from the first version. The
    triage and solver of that crew never see a maintainer's reply; its reviewer read the ticket's own replies whatever
    their date, which touches only its token count. Both runs saw 9 issues under later titles.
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
    --baseline results/baseline.jsonl --judge results/v2-judge-local.jsonl --desk results/v2-desk.jsonl \
    --cloud results/v2-warm-cloud.jsonl   # writes docs/index.html, data inside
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
issue, uv#16541, was recognised and answered from both learnings; the local crew recognised it without the correction, so
this is not a case the loop won.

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
  "mid"; the third did not change. For uv#16122 it rated both searches "mid" before and after. After the run
  `selflearning_status` gives the datapack's search quality and open to-dos: 16 of its 97 logged searches rated "high".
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

**A pack to query.** `dejafix.learnings_pack` copies the newest learnings into a datapack of their own, one
plain-text document per learning, with a link to its issue. The crew's conversations, which quote the issues, stay out.
`dejafix-uv-learnings` is shared read-only at <https://cloud.mekodata.ai/share/o3dxj4ex9JQNVn-Kp1Dj7w>: sign in to a
free Meko Cloud account to open it, then query it from Meko's web UI or any MCP client. It holds the 22 learnings of
the first version's Cloud run in November 2026, written from the maintainers' replies whatever their date. It is not a
record of the replay above, and it has not been refreshed: some of its issues have been completed since.

## Limits

- One repository and 41 tickets. On a history this small, one prompt with everything in it works as well.
- The judge is the same model as the crew. The order is blind and shuffled; the duplicate links are GitHub's own.
- The docs are today's (one pinned commit), not the docs as they were when each issue was opened. Every system gets the
  same docs, but a docs answer can be newer than the issue. The model may also have read uv's issues in training.
- The replay and the judge read the first 30 comments of an issue, and up to 3,000 characters of the maintainers' replies
  among them. 10 of the 17 repeats point to an issue with more comments than that, and for 6 of them (uv#1495, uv#2500,
  uv#4422) the maintainers wrote more further down, which neither the memory nor the judge has. On uv#1495 one wrote in
  July 2025 that a contribution would be accepted; the crew's reply on uv#15960, opened in September, still says "not in scope
  right now", and the judge calls it a match. On uv#15238 the cut took the last reply, "let's leave this open", and the
  learning called the issue closed. `dejafix.refresh` reads all comments.
- In the replay the reviewer's verdict on a draft is recorded and does not block or rewrite it: it approved 3 of the 19
  drafts for recognised issues. In the triage command you see its points and can send the draft back.
- What a learning says is as good as the agent that wrote it. The replay's learning of uv#1910 ends "Status: under
  consideration", which no maintainer wrote; the one of uv#17107 in the recorded session calls a subshell command a
  workaround, which a maintainer had only tried out. Read the learning that is shown before you approve.
- The local run stopped once on a fault in our own code (Meko's list tool returns the newest 20 memories, so an older
  learning looked missing). We fixed it and went on from the saved state, with the same learnings in a new datapack.
- On Meko Cloud 4 of the 124 searches returned more text than Claude Code shows an agent, so those agents saw a part of
  it or an error. The three tickets concerned came out right.
- The crew triages and answers. It does not write patches.

## Licence

MIT, see `LICENSE`. The uv issues and docs the runs read are not part of this repository.
