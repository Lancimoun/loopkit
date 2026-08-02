"""LOOPKIT self-check: the concurrency guard's auditor must catch an orphan AND
never libel a live one.

`tools/audit_lock.py` is what puts a mechanism behind doctrine #5 ("serialize
writes -- one writer"). But an auditor is itself a claim, and the claim here is
unusually load-bearing: every driver decides whether to start work based on what
this file says about the lock. Get it wrong in one direction and two drivers
collide; get it wrong in the other and the loop deadlocks itself forever on a
lock nobody holds.

So this pins BOTH directions, and specifically the DISCRIMINATING pair that an
age-based implementation would fail:

  * a FRESH lock naming an already-COMPLETE iteration is orphaned (age says
    "healthy", the rule says "over" -- the rule is right);
  * an OLD lock naming an unfinished iteration is NOT failed (age says "dead",
    the rule refuses to guess -- because a long iteration is legitimate).

A checker that only proves it catches the obvious case cannot tell you it hasn't
started crying wolf on correct input, and a checker that cries wolf gets ignored,
at which point it protects nothing.

Stdlib only, no network, no install -- same guarantee the templates make.
"""

import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))

import audit_lock  # noqa: E402

LOG = (
    "# Loop Log\n\n"
    "## 2026-01-02 - Iteration 42 COMPLETE (shipped the thing)\n"
    "**shipped:** a thing\n\n"
    "## 2026-01-01 - Iteration 41 COMPLETE (shipped another)\n"
    "**shipped:** another thing\n"
)


def lock(iteration, state="in_progress", owner="cron"):
    return f"iteration={iteration}\nowner={owner}\nstate={state}\npid=10032\n"


class OrphanDetection(unittest.TestCase):
    def test_lock_for_a_completed_iteration_is_orphaned(self):
        problems, _ = audit_lock.audit(lock(42), LOG, age_hours=37.0)
        self.assertTrue(problems)
        self.assertIn("ORPHANED", problems[0])

    def test_a_fresh_lock_for_a_completed_iteration_is_still_orphaned(self):
        # The discriminating case: age says "healthy", the rule says "over".
        # An age-threshold implementation passes this and is wrong.
        problems, _ = audit_lock.audit(lock(41), LOG, age_hours=0.1)
        self.assertTrue(problems, "youth must not excuse a lock whose iteration is logged done")

    def test_lock_for_an_unfinished_iteration_is_clean(self):
        problems, _ = audit_lock.audit(lock(43), LOG, age_hours=0.2)
        self.assertEqual(problems, [])


class RefusesToGuess(unittest.TestCase):
    def test_an_old_unfinished_lock_is_not_failed(self):
        # The other discriminating case: a long iteration is legitimate, so age
        # alone must never fail the check.
        problems, _ = audit_lock.audit(lock(43), LOG, age_hours=37.0)
        self.assertEqual(problems, [], "age alone must not prove a lock dead")

    def test_but_an_old_unfinished_lock_is_surfaced(self):
        # ...and it must not be silent either, or a dead driver hides forever.
        _, notes = audit_lock.audit(lock(43), LOG, age_hours=37.0)
        self.assertTrue(any("advisory" in n for n in notes))

    def test_a_pid_is_never_used_as_a_liveness_signal(self):
        # The lock records a PID that exited milliseconds after writing it, so a
        # PID check reports "not running" for every lock, live ones included.
        # Identical input with and without the field must behave identically.
        with_pid = audit_lock.audit(lock(43), LOG, age_hours=0.2)
        without = audit_lock.audit("iteration=43\nowner=cron\nstate=in_progress\n", LOG, 0.2)
        self.assertEqual(with_pid, without)


class Malformed(unittest.TestCase):
    def test_lock_without_an_iteration_number_is_caught(self):
        problems, _ = audit_lock.audit("owner=cron\nstate=in_progress\n", LOG, 0.1)
        self.assertTrue(problems)
        self.assertIn("MALFORMED", problems[0])

    def test_empty_lock_is_caught(self):
        problems, _ = audit_lock.audit("\n\n", LOG, 0.1)
        self.assertTrue(problems)

    def test_non_numeric_iteration_is_caught(self):
        problems, _ = audit_lock.audit("iteration=latest\n", LOG, 0.1)
        self.assertTrue(problems)


class LogParsing(unittest.TestCase):
    def test_completed_iterations_are_read_from_headings(self):
        self.assertEqual(audit_lock.completed_iterations(LOG), {41, 42})

    def test_an_in_progress_entry_does_not_count_as_complete(self):
        log = LOG + "\n## 2026-01-03 - Iteration 43 (in progress)\n**shipped:** wip\n"
        self.assertNotIn(43, audit_lock.completed_iterations(log))

    def test_lock_fields_parse_tolerantly(self):
        fields = audit_lock.parse_lock("# a comment\niteration = 7 \n\nowner=me\nbroken line\n")
        self.assertEqual(fields["iteration"], "7")
        self.assertEqual(fields["owner"], "me")


if __name__ == "__main__":
    unittest.main(verbosity=2)
