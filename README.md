<h1 align="center">LOOPKIT</h1>

<p align="center"><strong>A file-based operating system for self-improving autonomous work loops in Claude Code.</strong><br/>
Give an agent a mandate. LOOPKIT gives it a memory, a conscience, and a report card — five plain-Markdown files that survive any crash, session death, or context loss.</p>

<p align="center">
  <a href="https://github.com/Lancimoun/loopkit/actions/workflows/ci.yml"><img src="https://github.com/Lancimoun/loopkit/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/dependencies-zero%20(stdlib)-5ed7bd?style=flat-square" alt="Zero dependencies">
  <img src="https://img.shields.io/badge/format-plain%20Markdown-8b5cf6?style=flat-square" alt="Plain Markdown">
  <img src="https://img.shields.io/badge/License-MIT-blue?style=flat-square" alt="License: MIT">
</p>

<p align="center">
  <a href="#the-five-files">The five files</a> ·
  <a href="#why-files">Why files</a> ·
  <a href="#the-doctrine">The doctrine</a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="#the-graph-layer">The Graph layer</a> ·
  <a href="#provenance">Provenance</a>
</p>

---

## The problem

You want an AI agent to work on your behalf for days — *"maintain my projects, research daily, ship, draft — never post."* But the transcript is the wrong place for memory. Long-running agents suffer **context rot**, compaction silently erases in-context rules, and self-reported progress **drifts** away from reality.

LOOPKIT moves the agent's memory, rules, and scorecard **onto disk**, where a crash cannot touch them and every iteration re-reads them fresh.

## The five files

Copy `template/` into `<your-hub>/LOOP/`. That is the whole system — no runtime, no dependencies, nothing to install.

| File | Role |
|---|---|
| `CHARTER.md` | The law — mandate, hard rails, operating doctrine, the owner's schedule, token budget |
| `LOG.md` | Append-only history — every iteration scored `shipped / learned / kaizen / queue`, with a pinned Morning Briefing of decisions only the human can make |
| `FLEET.md` | State — every project graded A–F; grades order the work queue |
| `GOLDEN.md` | The exam — frozen regression tasks with verifiable pass criteria, so "getting better" is a number, not a feeling |
| `CAPTIONS.md` | The airlock — everything meant for the public drafts here and **never leaves without the human** |

## Why files?

Disk is truth. Every iteration re-reads the files with fresh eyes, **appends** rather than rewrites (context collapse is real — [arXiv:2510.04618](https://arxiv.org/abs/2510.04618)), and gets audited against actual repo state by an independent read-only step. The transcript is never load-bearing, so a compaction or a dead session costs nothing.

## The doctrine

Research-grounded, and battle-tested on day one.

1. **Disk is truth** — fresh eyes each iteration; the transcript is never load-bearing.
2. **Self-critique only counts with an external signal** — a lesson is logged only when attached to a green test, a landed push, or a revert ([arXiv:2310.01798](https://arxiv.org/abs/2310.01798): ungrounded reflection adds noise).
3. **Append, never rewrite, memory files.**
4. **Recurring lessons become skills** — procedural memory with trigger-style descriptions and a Gotchas section grown from real failures.
5. **Fan out reads, serialize writes** — parallel subagents only for independent read-only breadth; one writer. Once a cron heartbeat *and* an interactive session can both run, "one writer" needs a mechanism: `CHARTER.template.md` specifies the `.iteration.lock` protocol, and `tools/audit_lock.py` enforces it — a lock naming an iteration the log already records COMPLETE is *provably* orphaned, which beats guessing from age. (A recorded PID is never a liveness signal: it belongs to the shell that wrote the lock and exited milliseconds later, so it reports "not running" for every lock, live ones included.)
6. **One unit of verified work per iteration; test-gated commits.**
7. **The log is audited independently** — `tools/audit_log.py` checks the log against its own rules (unique + monotonic iterations, the mandated `shipped/learned/kaizen/queue` per entry, a briefing that isn't stale). The loop does not grade its own homework.
8. **Caps are the real stop** — cadence and token budgets are enforced; completion claims are advisory.
9. **Presentation is not provenance** — a number invites checking; a name in backticks merely *looks* checked, and that appearance is why nobody re-reads it. `tools/audit_prose_claims.py` resolves every backticked identifier in a document against the **AST** of the code it describes. It exists because a real fleet dashboard listed a library's four states, three of which had never been written — plausible names, invented rather than read, green for thirteen iterations. **A mention is not a definition**: the first version searched raw text, so a fabricated name was validated by the test written to guard against it. Evidence that can be satisfied by the sentence denying a claim is not evidence.
10. **Re-measure a queued item's premise before building it** — a plan ages against both the code and the tool that produced it. Five consecutive queue items in the reference loop were withdrawn or re-planned this way, including one whose *technique* was wrong while its target was right. Rank work by what it **unlocks**, never by what it costs: a cheap item that frees nothing outranks nothing, and "frees nothing" is a stop signal rather than a smaller win. An autonomous loop's real failure mode is not stopping too early — it is never stopping.

## Quickstart

```bash
# 1. Copy the five files into your project hub
cp -r loopkit/template/ <your-hub>/LOOP/
```

2. Fill the bracketed sections of `CHARTER.md` — mandate, rails, schedule, budget.
3. Add the standing-mandate stanza from `template/CLAUDE.snippet.md` to your project's `CLAUDE.md`, so any future session self-bootstraps.
4. Start it: `/loop` + your mandate (self-paced), or an interval (`/loop 25m …`). The loop reads `LOG.md`, works the `FLEET.md` queue, logs its scorecard, and re-arms.
5. Batch every human decision into the Morning Briefing. **Never let the loop block on you.**

## The Graph layer

*Optional. The five files run the open-ended outer Loop; reach for this only when a sub-objective has structure the Loop shouldn't have to re-derive.*

Some objectives aren't open-ended — they have a **known decomposition** with real dependencies, and steps only a human may authorize (a production deploy, anything in the `CAPTIONS.md` airlock). For those, wrap the sub-objective in a **Graph of Loops**: the Graph holds the structure and invariants; inside a node, a Loop does the open-ended work — write, test, revise — and hands back only once its exit check passes. *The Graph never writes the code; the Loop never decides the route.*

One stdlib file — [`tools/graph.py`](tools/graph.py) — enforces the rule that makes this safe: **every edge is gated.** A node can't unblock its successors until its own gate passes, so a failing node short-circuits everything downstream (`BLOCKED`, never run) instead of letting a bad result flow on. A `gated=True` node is default-denied: it reports `AWAITING` until a trusted caller supplies a reviewed node name in the explicit authorization set. The engine validates that set but does not authenticate the human; that remains the caller's boundary.

The graph seals its reviewed plan before callbacks run, retains passed in-memory state so an authorized resume cannot rebuild or redeploy twice, validates every gate result, and requires an explicit `reset()` for a fresh execution. Those invariants are pinned in both directions by [`tests/test_graph.py`](tests/test_graph.py), while [`examples/release_graph.py`](examples/release_graph.py) is an executable, provider-free release simulation under the same CI.

This is a scheduling guard, not a code sandbox. Node callbacks are trusted,
same-process code; the caller must keep a gated side effect inside its gated node
and obtain the authorization set from an authenticated approval boundary.

**Outer Loop; inner Graphs of Loops** — don't graph-ify the maintenance mandate itself. The full pattern, with a worked release-pipeline example, is in [`docs/graph-of-loops.md`](docs/graph-of-loops.md).

## What CI enforces

The suite runs on every push and locks LOOPKIT's own README-truth rule *on LOOPKIT*: the file table above must agree with `template/` in both directions, the spelled-out count must match, cited paths must resolve, the experience-report PDF must be over 1 KB, and the `CHARTER.template.md` placeholders must stay intact. Proven red-first against three drift modes — because a kit about honest self-measurement that could not measure itself would be the joke it warns against. The optional Graph engine ships with its own invariant tests (`tests/test_graph.py`), and the concurrency guard's auditor with its own (`tests/test_audit_lock.py`) — both discovered by the same `unittest` run. The lock tests deliberately pin the *discriminating pair*: a **fresh** lock over an already-COMPLETE iteration is caught, while an **old** lock over an unfinished one is not — an age-threshold implementation gets both wrong, and either mistake is expensive (a collision, or a loop deadlocked on a lock nobody holds).

## Provenance

Extracted from a real day-one build: **14 iterations, 10 commits across 6 repos**, a 3-agent portfolio audit, 2 verify-skills, and a CI failure caught and fixed on the real runner — and *this very sentence* was corrected by the loop's own audit step after it originally over-claimed the commit count. The full write-up is in [`docs/Loop-Engineering-Experience-Report.pdf`](docs/Loop-Engineering-Experience-Report.pdf).

Patterns it stands on: Ralph loops ([ghuntley.com/ralph](https://ghuntley.com/ralph)), ACE delta-updates ([arXiv:2510.04618](https://arxiv.org/abs/2510.04618)), Voyager skill libraries ([arXiv:2305.16291](https://arxiv.org/abs/2305.16291)), Anthropic's multi-agent economics, and the MAST failure taxonomy ([arXiv:2503.13657](https://arxiv.org/abs/2503.13657)).


## Further reading

This loop is the system both of these were written from — every incident in them is a real cycle in its log.

- [**Build an AI system that can be proven wrong**](https://lancimoun.github.io/writing/proven-wrong.html) — the prediction ledger this repo implements, and why the hit rate is published and never gated.
- [**Your AI agent's tests are lying to you**](https://lancimoun.github.io/writing/fake-tests.html) — five ways a check passes while verifying nothing, all five found in this loop's own gates.

---

<p align="center"><sub>MIT · Built by <a href="https://github.com/Lancimoun">Architect L.</a> with Claude Code</sub></p>
