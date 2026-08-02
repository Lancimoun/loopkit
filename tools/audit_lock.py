"""Audit a loop's concurrency guard. A lock must not outlive the iteration that took it.

Why this exists
---------------
LOOPKIT's doctrine #5 says "fan out reads, **serialize writes** — one writer."
That is the right rule, and until this file the kit shipped no mechanism for it:
an adopter running a cron heartbeat *and* an interactive session has two drivers
that can write the same files, and nothing told them how to stop. Doctrine #7
("the log is audited independently") had `audit_log.py` behind it; #5 had a
sentence. This is the missing half.

The protocol is one file, `.iteration.lock`, described in `CHARTER.template.md`:
take it atomically before working, release it only **after** the LOG scorecard is
appended. The fragile part is the release. A driver that dies mid-iteration --
context exhaustion, a closed laptop, a crash -- never reaches its cleanup, and the
lock simply stays. Every later driver then reads a lock that claims an iteration
is in flight when nothing is running.

Nothing notices, for a reason worth stating plainly: **the lock is gitignored.**
It never appears in `git status`, never shows in a diff, and no review will ever
surface it. Gitignored state needs an auditor *more* than tracked state, not less.

The mechanical rule
-------------------
Staleness can be decided with no heuristic at all:

    **A lock naming an iteration that the LOG already records as COMPLETE is
    provably orphaned.** That iteration is over; only its release step failed to
    run. Two facts that cannot both be true of a live iteration.

Age can never prove a lock dead -- a long iteration is legitimately slow -- so age
is reported as ADVISORY and never fails this check on its own. Judging liveness by
a recorded PID is worse than useless: the PID belongs to the shell that *wrote*
the lock and exited milliseconds later, so a PID check reports "not running" for
every lock, including live ones, and hands you a green light to collide.

  ORPHANED  the lock names iteration N and `Iteration N COMPLETE` is in the LOG.
  MALFORMED the lock carries no `iteration=` field, so no driver can reason about it.
  advisory  old, but its iteration is NOT logged complete -- possibly a long run,
            possibly a dead driver. Reported, never failed: this refuses to guess.
  clean     no lock, or a lock for an iteration still genuinely in flight.

Read-only. It never deletes a lock -- removing another driver's lock is exactly
the collision it exists to prevent. The owning driver, or a human, releases it.

Usage:  python tools/audit_lock.py [LOOP_DIR]      (default: current directory)
"""

import os
import re
import sys
import time

# Purely advisory: a long iteration is legitimate, so age never fails the check.
ADVISORY_AGE_HOURS = 2.0

LOCK_NAME = ".iteration.lock"
LOG_NAME = "LOG.md"


def parse_lock(text):
    """`key=value` lines -> dict. Unknown keys are kept, never rejected."""
    fields = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        fields[key.strip().lower()] = value.strip()
    return fields


def completed_iterations(log_text):
    """Iteration numbers the LOG records as COMPLETE."""
    return {int(n) for n in re.findall(r"^##\s.*?Iteration\s+(\d+)\s+COMPLETE", log_text, re.M)}


def audit(lock_text, log_text, age_hours=0.0):
    """Return (problems, notes). Pure: no clock, no filesystem, no git."""
    problems, notes = [], []
    fields = parse_lock(lock_text)
    raw = fields.get("iteration", "")

    if not raw.isdigit():
        problems.append(
            "MALFORMED: the lock carries no numeric `iteration=` field, so no driver can "
            "tell which iteration holds it or whether that iteration ever finished"
        )
        return problems, notes

    number = int(raw)
    owner = fields.get("owner", "?")
    state = fields.get("state", "?")

    if number in completed_iterations(log_text):
        problems.append(
            f"ORPHANED: the lock is held for iteration {number} (owner={owner}, state={state}), "
            f"but the LOG already records `Iteration {number} COMPLETE`. That iteration is over "
            f"and only its release step failed to run -- the guard is now lying to every future "
            f"driver. Release it (the owner or a human), then re-run this check."
        )
        return problems, notes

    if age_hours >= ADVISORY_AGE_HOURS:
        notes.append(
            f"advisory: lock for iteration {number} is {age_hours:.1f}h old and that iteration "
            f"is not logged complete. Could be a long run or a dead driver -- this will not "
            f"guess. Judge by activity (recent commits, recent mtimes), never by PID."
        )
    else:
        notes.append(
            f"lock held for iteration {number} ({age_hours:.1f}h old) -- an iteration is mid-flight"
        )
    return problems, notes


def main(argv):
    loop_dir = argv[1] if len(argv) > 1 else "."
    lock_path = os.path.join(loop_dir, LOCK_NAME)
    log_path = os.path.join(loop_dir, LOG_NAME)

    print("=== concurrency-guard audit (a lock must not outlive its iteration) ===")

    if not os.path.exists(lock_path):
        print(f"  no {LOCK_NAME} in {loop_dir} -- no iteration claims to be mid-flight")
        print("\n  PASS — nothing is holding the guard.")
        return 0

    try:
        with open(lock_path, encoding="utf-8", errors="replace") as fh:
            lock_text = fh.read()
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            log_text = fh.read()
    except OSError as e:
        print(f"  cannot read the guard's files: {e}")
        return 2

    age_hours = (time.time() - os.path.getmtime(lock_path)) / 3600.0
    problems, notes = audit(lock_text, log_text, age_hours)

    for n in notes:
        print("  ", n)
    if not problems:
        print("\n  PASS — the guard reflects a real, unfinished iteration.")
        return 0
    print()
    for p in problems:
        print("  FAIL:", p)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
