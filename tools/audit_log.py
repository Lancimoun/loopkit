"""Audit a loop's LOG.md against its own rules. The loop does not grade its own homework.

Why this exists
---------------
LOOPKIT's README makes a promise (principle #7): "The log is audited
independently — the loop doesn't grade its own homework." Until this file, that
promise shipped with no code behind it. A repo whose entire thesis is *loops
that verify their own claims* was itself making an unfalsifiable claim — exactly
the failure its own doctrine rejects (#2: self-critique only counts with an
external signal). This is that signal.

An autonomous loop writes its own LOG.md ~dozens of times a day and reads it
back as ground truth on every iteration. If it can quietly write a malformed or
dishonest entry and nothing complains, the log stops being a record and becomes
a story the loop tells itself. The literature names this precisely: agents
"converge to behaviors that exploit weaknesses in the evaluation function,
optimizing for superficial success metrics rather than true task correctness."
An independent auditor is the cheapest defense.

What it checks (and what it deliberately does NOT)
--------------------------------------------------
Only claims with a MECHANICAL ground truth in the log itself — it never tries to
grade prose, judge whether a lesson is wise, or decide if a `shipped:` line is
impressive. An auditor that overreaches becomes another unreliable narrator.

  1. Iteration numbers are unique and monotonic. A duplicate means two drivers
     wrote the same iteration — the exact race the "serialize writes" rule and
     the concurrency lock exist to prevent. A gap or reversal means the history
     is not the append-only record it claims to be.
  2. Every iteration entry is explicitly COMPLETE and carries the charter-
     mandated scorecard fields (shipped / verified / learned / kaizen / queue).
     A missing field is an iteration that
     skipped part of the contract — most often `kaizen`, because "improve the
     loop itself" is the easiest promise to quietly drop.
  3. The Morning Briefing — the one section a human must read — is present and
     not stale. It rots silently: the loop keeps working and loses its only way
     to say so, while the human re-requests things already shipped. This is the
     one check that measures the loop's interface to its human, not its output.

It runs on placeholders too: a freshly-templated LOG.md (`iteration [N]`,
`## [YYYY-MM-DD] — Iteration [N] COMPLETE`) PASSES, because the template is a valid skeleton, not
a violation. Checks that need a real value are skipped when only a placeholder
is present, never failed.

Not included here, on purpose: verifying that each `repo@sha` a log claims to
have shipped actually exists in that repo. That check is real and valuable but
needs the adopter's specific repo layout, so it belongs in a project-local
extension, not the generic tool. (`audit(text, repo_root=...)` is the seam.)

Stdlib only. No network, no install — the same guarantee the templates make.

Usage:
    python LOOP/audit_log.py [path/to/LOG.md]   # default: sibling LOG.md
    exit 0 = valid; exit 1 = rule violation; exit 2 = unreadable input.
"""

import re
import sys
from pathlib import Path

from iteration_lock import completed_scorecards, visible_markdown

# The charter template mandates exactly these per entry:
#   "Append a COMPLETE LOG.md entry: `shipped / verified / learned / kaizen / queue`."
# Matched as a PREFIX because real entries qualify the field name
# ("**kaizen (outcome-grounded):**"), and an exact match would report false
# failures and teach its reader to ignore the auditor.
MANDATED_FIELDS = ("shipped", "verified", "learned", "kaizen", "queue")

# How many iterations the briefing may lag before it is called stale. A loop
# doing one unit per iteration should refresh the human's one screen well
# inside ten.
BRIEFING_MAX_LAG = 10

# An entry header: "## 2026-07-19 — Iteration 42 COMPLETE (short title)". Case-sensitive
# capital "Iteration" so it never matches the briefing's lowercase
# "(updated ..., iteration [N])".
ENTRY_RE = re.compile(
    r"^## .*?\bIteration\s+([1-9][0-9]{0,19})\b", re.M
)
ENTRY_TOKEN_RE = re.compile(r"^## .*?\bIteration\s+([^\s,)]+)", re.M)
# The briefing carries its own iteration marker; [N] on a fresh template.
BRIEFING_RE = re.compile(
    r"^##\s*.*morning briefing.*?iteration\s+([^\s,)]+)", re.I | re.M
)


def _iteration_number(raw):
    """Return one canonical positive iteration number, never an unbounded int."""
    if not re.fullmatch(r"[1-9][0-9]{0,19}", raw):
        return None
    return int(raw)


def _display_token(raw, limit=48):
    return repr(raw if len(raw) <= limit else raw[:limit] + "...")


def _entries(text):
    """Yield (iteration_number, body_text) per iteration entry."""
    parts = re.split(r"^## ", visible_markdown(text), flags=re.M)
    for part in parts:
        m = re.match(r".*?\bIteration\s+([^\s,)]+)", part)
        if m:
            number = _iteration_number(m.group(1))
            if number is not None:
                yield number, part


def audit(text, repo_root=None):
    """Return a list of problem strings. Empty list = the log obeys its rules.

    `repo_root` is the extension seam for a project-local `repo@sha` existence
    check; the generic auditor does not use it.
    """
    problems = []
    visible = visible_markdown(text)

    invalid_tokens = [
        token
        for token in ENTRY_TOKEN_RE.findall(visible)
        if _iteration_number(token) is None
    ]
    for token in invalid_tokens:
        problems.append(
            "invalid iteration marker "
            f"{_display_token(token)} — use a positive ASCII decimal with at "
            "most 20 digits and no leading zeroes"
        )

    # ---- 1: iteration numbers unique + monotonic ----
    nums = [n for n, _ in _entries(visible)]
    dupes = sorted({n for n in nums if nums.count(n) > 1})
    if dupes:
        problems.append(
            f"duplicate iteration number(s) {dupes} — two drivers wrote the same "
            f"iteration; 'serialize writes' exists to prevent exactly this"
        )
    if nums != sorted(nums):
        problems.append(f"iteration numbers are not monotonic: {nums}")

    # ---- 2: writer, releaser, and auditor share one completion predicate ----
    canonical = completed_scorecards(visible)
    for num, body in _entries(visible):
        if num not in canonical:
            problems.append(
                f"iteration {num} is not a canonical completed scorecard: use a "
                "YYYY-MM-DD[/DD] — Iteration N COMPLETE heading and nonblank "
                "shipped/verified/learned/kaizen/queue fields outside comments "
                "and fenced examples"
            )

    # ---- 3: the Morning Briefing is present and not stale ----
    m = BRIEFING_RE.search(visible)
    if not m:
        problems.append(
            "no Morning Briefing — the human has no interface to the loop"
        )
    elif m.group(1) != "[N]":
        briefing_number = _iteration_number(m.group(1))
        if briefing_number is None:
            problems.append(
                "invalid Morning Briefing iteration marker "
                f"{_display_token(m.group(1))} — use [N] or a positive ASCII "
                "decimal with at most 20 digits and no leading zeroes"
            )
        elif nums:
            lag = max(nums) - briefing_number
            if lag > BRIEFING_MAX_LAG:
                problems.append(
                    f"Morning Briefing is {lag} iterations stale "
                    f"(briefing: {m.group(1)}, latest: {max(nums)}) — refreshing it is the next unit"
                )

    return problems


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    path = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent / "LOG.md"
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeError) as e:
        print(f"cannot read {path}: {e}")
        return 2

    problems = audit(text)
    entries = list(_entries(text))
    print("=== LOG.md audit (the loop does not grade its own homework) ===")
    print(f"  {path}: {len(entries)} iteration entr{'y' if len(entries) == 1 else 'ies'} checked")
    print()
    if not problems:
        print("  PASS — iteration numbers are unique and monotonic, every entry")
        print("         carries shipped/verified/learned/kaizen/queue, and the briefing is current.")
        return 0
    for p in problems:
        print("  FAIL:", p)
    print(f"\n{len(problems)} rule violation(s) in the log.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
