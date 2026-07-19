"""LOOPKIT self-check: the log auditor must catch violations AND clear clean logs.

`tools/audit_log.py` is what makes README principle #7 ("the log is audited
independently") a real signal instead of a slogan. But an auditor is itself a
claim — "I catch dishonest logs" — and an unchecked auditor is the very thing
LOOPKIT preaches against. So this pins BOTH directions of every rule: each
violation is caught, and the clean/templated case is NOT flagged. A checker that
only proves it catches bugs cannot tell you it hasn't started crying wolf on
correct input, and a checker that cries wolf gets ignored, at which point it
protects nothing.

It also runs the auditor against LOOPKIT's own shipped `LOG.template.md`: the
skeleton a new adopter starts from must pass its own auditor, placeholders and
all, or the tool contradicts the template it ships beside.

Stdlib only, no network, no install -- same guarantee the templates make.
"""

import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))

import audit_log  # noqa: E402


def entry(n, fields=("shipped", "learned", "kaizen", "queue")):
    lines = [f"## 2026-07-19 — Iteration {n} (unit {n})"]
    for f in fields:
        # kaizen is written qualified in real logs; keep that shape here.
        name = "kaizen (outcome-grounded)" if f == "kaizen" else f
        lines.append(f"**{name}:** something for {f}")
    return "\n".join(lines) + "\n"


def log(briefing_iter="3", entries=(1, 2, 3)):
    head = "# Loop Log\n\n"
    if briefing_iter is not None:
        head += f"## ☀ MORNING BRIEFING for Owner (updated 2026-07-19, iteration {briefing_iter})\n1. do the thing\n\n"
    return head + "\n".join(entry(n) for n in entries)


class TestClean(unittest.TestCase):
    def test_a_well_formed_log_passes(self):
        self.assertEqual(audit_log.audit(log()), [])

    def test_the_shipped_template_passes_its_own_auditor(self):
        # The skeleton a new adopter starts from, placeholders and all.
        path = os.path.join(REPO, "template", "LOG.template.md")
        with open(path, encoding="utf-8") as fh:
            problems = audit_log.audit(fh.read())
        self.assertEqual(problems, [], f"template should pass its own auditor: {problems}")

    def test_placeholder_briefing_is_not_called_stale(self):
        # A fresh template briefing reads "iteration [N]" — a placeholder, not a
        # stale number. It must not be flagged.
        text = log(briefing_iter="[N]")
        self.assertFalse(any("stale" in p for p in audit_log.audit(text)))


class TestCatches(unittest.TestCase):
    def test_duplicate_iteration_number_fails(self):
        text = log(entries=(1, 2, 2))
        self.assertTrue(any("duplicate" in p for p in audit_log.audit(text)))

    def test_non_monotonic_numbers_fail(self):
        text = log(briefing_iter="3", entries=(1, 3, 2))
        self.assertTrue(any("monotonic" in p for p in audit_log.audit(text)))

    def test_missing_mandated_field_fails(self):
        # An entry with no kaizen — the field most often quietly dropped.
        broken = log().replace("**kaizen (outcome-grounded):** something for kaizen", "")
        problems = audit_log.audit(broken)
        self.assertTrue(any("kaizen" in p and "missing" in p for p in problems))

    def test_absent_briefing_fails(self):
        text = log(briefing_iter=None)
        self.assertTrue(any("Briefing" in p for p in audit_log.audit(text)))

    def test_stale_briefing_fails(self):
        # Briefing pinned to iteration 1 while the log has reached 40.
        text = log(briefing_iter="1", entries=tuple(range(1, 41)))
        self.assertTrue(any("stale" in p for p in audit_log.audit(text)))


if __name__ == "__main__":
    unittest.main()
