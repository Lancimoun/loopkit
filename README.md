# LOOPKIT

[![CI](https://github.com/Lancimoun/loopkit/actions/workflows/ci.yml/badge.svg)](https://github.com/Lancimoun/loopkit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**A file-based operating system for self-improving autonomous work loops in Claude Code.**

You give the loop a mandate ("maintain my projects, research daily, ship, draft — never post"). LOOPKIT gives it a memory, a conscience, and a report card — five plain-Markdown files that survive any crash, any session death, any context loss:

| File | Role |
|---|---|
| `CHARTER.md` | The law: mandate, hard rails, operating doctrine, the owner's schedule, token budget |
| `LOG.md` | Append-only history: every iteration scored `shipped / learned / kaizen / queue`, with a pinned Morning Briefing of decisions only the human can make |
| `FLEET.md` | State: every project graded A–F; grades order the work queue |
| `GOLDEN.md` | The exam: frozen regression tasks with verifiable pass criteria — "getting better" as a number, not a feeling |
| `CAPTIONS.md` | The airlock: everything meant for the public (posts, announcements) drafts here and never leaves without the human |

## Why files?

Because the transcript is the wrong place for memory. Long-running agents suffer context rot, compaction erases in-context rules, and self-reported progress drifts. Disk is truth: every iteration re-reads the files fresh, appends rather than rewrites (context collapse is real — arXiv:2510.04618), and gets audited against actual repo state by an independent read-only agent weekly.

## The doctrine (research-grounded, day-one battle-tested)

1. **Disk is truth** — fresh eyes each iteration; the transcript is never load-bearing.
2. **Self-critique only counts with an external signal** — a lesson is logged only when attached to a green test, a landed push, a revert (arXiv:2310.01798 says ungrounded reflection adds noise).
3. **Append, never rewrite, memory files.**
4. **Recurring lessons become skills** — procedural memory with trigger-style descriptions and a Gotchas section grown from real failures.
5. **Fan out reads, serialize writes** — parallel subagents only for independent read-only breadth; one writer.
6. **One unit of verified work per iteration; test-gated commits.**
7. **The log is audited independently** — `tools/audit_log.py` checks the log against its own rules (unique + monotonic iterations, the mandated `shipped/learned/kaizen/queue` per entry, a briefing that isn't stale); the loop doesn't grade its own homework.
8. **Caps are the real stop** — cadence and token budgets enforced; completion claims advisory.

## Quickstart

1. Copy `template/` files into `<your-hub>/LOOP/`, fill the bracketed sections of `CHARTER.md` (mandate, rails, schedule, budget).
2. Add the standing-mandate stanza from `template/CLAUDE.snippet.md` to your project's `CLAUDE.md` so any future session self-bootstraps.
3. Start it: `/loop` + your mandate (self-paced), or an interval (`/loop 25m …`). The loop reads `LOG.md`, works the `FLEET.md` queue, logs, and re-arms.
4. Batch every human decision into the Morning Briefing. Never let the loop block on you.

## Provenance

Extracted from a real day-one build: 14 iterations, 10 commits across 6 repos, a 3-agent portfolio audit, 2 verify-skills, a CI failure caught and fixed on the real runner — and this very sentence corrected by the loop's own audit step after it originally over-claimed the commit count — written up in `docs/Loop-Engineering-Experience-Report.pdf`. Patterns it stands on: Ralph loops (ghuntley.com/ralph), ACE delta-updates (arXiv:2510.04618), Voyager skill libraries (arXiv:2305.16291), Anthropic's multi-agent economics, MAST failure taxonomy (arXiv:2503.13657).

MIT. Built by [Lance Jilliard Galicia](https://github.com/Lancimoun) with Claude Code.
