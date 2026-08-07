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

LOOPKIT's durable state is five plain-Markdown files. Three Python 3.11+,
stdlib-only control tools make the multi-writer boundary executable; there is no
package install, service, or database.

| File | Role |
|---|---|
| `CHARTER.md` | The law — mandate, hard rails, operating doctrine, the owner's schedule, token budget |
| `LOG.md` | Append-only history — every completed iteration scored `shipped / verified / learned / kaizen / queue`, with a pinned Morning Briefing of decisions only the human can make |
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
5. **Fan out reads, serialize writes** — parallel subagents only for independent read-only breadth; one writer. Once a heartbeat *and* an interactive session can both run, "one writer" needs a mechanism: `tools/iteration_lock.py` owns one canonical, exclusive, leased `.iteration.lock` record; `tools/audit_lock.py` reads it with the same strict parser and the same COMPLETE-scorecard predicate. A PID is useful context but never sufficient liveness evidence.
6. **One unit of verified work per iteration; test-gated commits.**
7. **The log is audited independently** — `tools/audit_log.py` checks the log against its own rules (unique + monotonic iterations, explicit COMPLETE headings, the mandated `shipped/verified/learned/kaizen/queue` per entry, and a briefing that isn't stale). The loop does not grade its own homework.
8. **Caps are the real stop** — cadence and token budgets are enforced; completion claims are advisory.
9. **Presentation is not provenance** — a number invites checking; a name in backticks merely *looks* checked, and that appearance is why nobody re-reads it. `tools/audit_prose_claims.py` resolves every backticked identifier in a document against the **AST** of the code it describes. It exists because a real fleet dashboard listed a library's four states, three of which had never been written — plausible names, invented rather than read, green for thirteen iterations. **A mention is not a definition**: the first version searched raw text, so a fabricated name was validated by the test written to guard against it. Evidence that can be satisfied by the sentence denying a claim is not evidence.
10. **Re-measure a queued item's premise before building it** — a plan ages against both the code and the tool that produced it. Five consecutive queue items in the reference loop were withdrawn or re-planned this way, including one whose *technique* was wrong while its target was right. Rank work by what it **unlocks**, never by what it costs: a cheap item that frees nothing outranks nothing, and "frees nothing" is a stop signal rather than a smaller win. An autonomous loop's real failure mode is not stopping too early — it is never stopping.

## Quickstart

```bash
# Run these commands from the root of a cloned LOOPKIT repository.
HUB="/absolute/path/to/your-hub"

# 1. Install the five state files under their live names.
mkdir -p "$HUB/LOOP"
cp template/CHARTER.template.md "$HUB/LOOP/CHARTER.md"
cp template/LOG.template.md "$HUB/LOOP/LOG.md"
cp template/FLEET.template.md "$HUB/LOOP/FLEET.md"
cp template/GOLDEN.template.md "$HUB/LOOP/GOLDEN.md"
cp template/CAPTIONS.template.md "$HUB/LOOP/CAPTIONS.md"

# 2. Install the control tools beside LOG.md.
cp tools/iteration_lock.py "$HUB/LOOP/iteration_lock.py"
cp tools/audit_lock.py "$HUB/LOOP/audit_lock.py"
cp tools/audit_log.py "$HUB/LOOP/audit_log.py"

# 3. Keep the runtime lease out of versioned memory.
printf '\n/LOOP/.iteration.lock\n' >> "$HUB/.gitignore"

# 4. Prove the installed bundle from the hub root.
cd "$HUB"
python LOOP/iteration_lock.py status
python LOOP/iteration_lock.py --selftest
python LOOP/audit_lock.py --selftest
python LOOP/audit_log.py
```

5. Fill the bracketed sections of `CHARTER.md` — mandate, rails, schedule, budget.
6. Add the standing-mandate stanza from `template/CLAUDE.snippet.md` to your project's `CLAUDE.md`, so any future session self-bootstraps.
7. Start it: `/loop` + your mandate (self-paced), or an interval (`/loop 25m …`). The loop reads `LOG.md`, works the `FLEET.md` queue, acquires exactly one unit, and follows the charter's two-phase close.
8. Batch every human decision into the Morning Briefing. **Never let the loop block on you.**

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

The suite runs on every push and locks LOOPKIT's own README-truth rule *on LOOPKIT*: the file table above must agree with `template/` in both directions, the spelled-out count must match, cited paths must resolve, the experience-report PDF must be over 1 KB, and the `CHARTER.template.md` placeholders must stay intact. Proven red-first against three drift modes — because a kit about honest self-measurement that could not measure itself would be the joke it warns against. The optional Graph engine ships with invariant tests (`tests/test_graph.py`). The concurrency suite proves canonical UTF-8/LF bytes, process-level exclusive acquisition, fail-closed malformed/partial state, exact leased release, hostile Markdown examples, copied-bundle pathing, and stable CLI exits (`tests/test_iteration_lock.py`, `tests/test_audit_lock.py`). Auditor and releaser share the same strict completion predicate: a **fresh** lock over a full COMPLETE scorecard is orphaned, while an **old** lock over unfinished work is advisory only.

## Provenance

Extracted from a real day-one build: **14 iterations, 10 commits across 6 repos**, a 3-agent portfolio audit, 2 verify-skills, and a CI failure caught and fixed on the real runner — and *this very sentence* was corrected by the loop's own audit step after it originally over-claimed the commit count. The full write-up is in [`docs/Loop-Engineering-Experience-Report.pdf`](docs/Loop-Engineering-Experience-Report.pdf).

Patterns it stands on: Ralph loops ([ghuntley.com/ralph](https://ghuntley.com/ralph)), ACE delta-updates ([arXiv:2510.04618](https://arxiv.org/abs/2510.04618)), Voyager skill libraries ([arXiv:2305.16291](https://arxiv.org/abs/2305.16291)), Anthropic's multi-agent economics, and the MAST failure taxonomy ([arXiv:2503.13657](https://arxiv.org/abs/2503.13657)).

---

<p align="center"><sub>MIT · Built by <a href="https://github.com/Lancimoun">Architect L.</a> with Claude Code</sub></p>
