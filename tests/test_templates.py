"""LOOPKIT self-check: the README must not lie about the templates.

LOOPKIT ships stdlib control code plus five Markdown templates and a README
explaining them. Documentation drift is still a production bug: rename a
template, add a sixth file, change "five" to "six" in one place and not the
other, and the repo quietly starts lying to whoever clones it. Nothing else
catches that. A repo whose product includes operating doctrine has documentation
as a production surface.

This is LOOPKIT's own README-truth rule, applied to LOOPKIT. The charter it
ships tells the loop: "after a feature ships, grep the README for claims that
now contradict it." A project that preaches that and cannot enforce it on
itself is exactly the kind of unfalsifiable claim its own doctrine rejects
(doctrine #2: self-critique only counts with an external signal).

Stdlib only, no network, no install -- same guarantee the templates make.
"""

import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(REPO, "README.md")
TEMPLATE_DIR = os.path.join(REPO, "template")

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def readme():
    with open(README, encoding="utf-8") as fh:
        return fh.read()


class ReadmeMatchesTemplates(unittest.TestCase):
    def setUp(self):
        self.text = readme()
        # Files named in the README's role table, e.g. | `CHARTER.md` | The law... |
        self.claimed = re.findall(r"^\|\s*`([A-Z]+\.md)`\s*\|", self.text, re.M)
        self.assertTrue(self.claimed, "README role table parsed as empty -- did its format change?")

    def test_every_file_the_readme_names_has_a_template(self):
        missing = []
        for name in self.claimed:
            stem = name[:-3]  # CHARTER.md -> CHARTER
            if not os.path.isfile(os.path.join(TEMPLATE_DIR, f"{stem}.template.md")):
                missing.append(f"{name} -> template/{stem}.template.md")
        self.assertEqual(
            missing, [],
            "README promises files that template/ does not ship: %s. Anyone "
            "following the Quickstart would copy a directory missing them." % missing,
        )

    def test_every_template_is_named_in_the_readme(self):
        # The other direction: an orphan template nobody documents. Copy-pasting
        # template/ then wondering what the extra file is for is the same drift
        # wearing a different hat.
        orphans = []
        for f in sorted(os.listdir(TEMPLATE_DIR)):
            if not f.endswith(".template.md"):
                continue
            name = f.replace(".template.md", ".md")
            if name not in self.claimed:
                orphans.append(f)
        self.assertEqual(
            orphans, [],
            "template/ ships files the README never explains: %s" % orphans,
        )

    def test_the_spelled_out_count_matches_reality(self):
        # "...a report card — five plain-Markdown files that survive any crash"
        m = re.search(r"\b(%s)\s+plain-Markdown files" % "|".join(NUMBER_WORDS), self.text)
        self.assertIsNotNone(
            m, "README no longer states a spelled-out file count in the form "
               "'<word> plain-Markdown files' -- if the wording changed, update this test."
        )
        claimed = NUMBER_WORDS[m.group(1)]
        self.assertEqual(
            claimed, len(self.claimed),
            "README says %r (%d) plain-Markdown files but its own table lists %d: %s. "
            "A number in prose and a number in a table drift apart the moment one "
            "is edited alone." % (m.group(1), claimed, len(self.claimed), self.claimed),
        )


class ReferencedPathsExist(unittest.TestCase):
    """Every repo-relative path the README points at must resolve.

    A broken path in a Quickstart is worse than a broken link in prose: it is
    an instruction the reader will actually try to follow.
    """

    def test_paths_mentioned_in_backticks_resolve(self):
        text = readme()
        # `template/CLAUDE.snippet.md`, `docs/....pdf` -- backticked repo paths
        candidates = set(re.findall(r"`((?:template|docs)/[^`]+)`", text))
        self.assertTrue(candidates, "expected the README to reference template/ and docs/ paths")
        missing = [p for p in sorted(candidates) if not os.path.exists(os.path.join(REPO, p))]
        self.assertEqual(
            missing, [], "README references paths that do not exist: %s" % missing
        )

    def test_the_experience_report_pdf_is_actually_shipped(self):
        # Provenance leans on this PDF as its evidence. If the file is absent the
        # claim becomes unfalsifiable -- the exact failure doctrine #2 rejects.
        text = readme()
        m = re.search(r"`(docs/[^`]+\.pdf)`", text)
        self.assertIsNotNone(m, "README's Provenance no longer cites a PDF")
        path = os.path.join(REPO, m.group(1))
        self.assertTrue(os.path.isfile(path), "cited but missing: %s" % m.group(1))
        self.assertGreater(
            os.path.getsize(path), 1024,
            "%s exists but is suspiciously small -- a truncated or LFS-stub PDF "
            "still satisfies a naive existence check" % m.group(1),
        )


class TemplatesAreUsable(unittest.TestCase):
    def test_no_template_is_empty(self):
        empties = [
            f for f in sorted(os.listdir(TEMPLATE_DIR))
            if f.endswith(".md")
            and os.path.getsize(os.path.join(TEMPLATE_DIR, f)) < 50
        ]
        self.assertEqual(empties, [], "templates present but effectively empty: %s" % empties)

    def test_charter_template_still_has_fillable_placeholders(self):
        # The Quickstart says: "fill the bracketed sections of CHARTER.md".
        # If a real value ever gets committed over the placeholders, the
        # instruction becomes a lie and someone ships Lance's mandate as theirs.
        path = os.path.join(TEMPLATE_DIR, "CHARTER.template.md")
        with open(path, encoding="utf-8") as fh:
            body = fh.read()
        self.assertRegex(
            body, r"\[[^\]]+\]",
            "CHARTER.template.md has no [bracketed] placeholders left, but the "
            "README's Quickstart tells users to fill them in.",
        )

    def test_multi_driver_template_invokes_the_canonical_writer(self):
        charter = os.path.join(TEMPLATE_DIR, "CHARTER.template.md")
        with open(charter, encoding="utf-8") as fh:
            body = fh.read()
        self.assertIn("python LOOP/iteration_lock.py status", body)
        self.assertIn("python LOOP/iteration_lock.py acquire", body)
        self.assertIn("python LOOP/iteration_lock.py release", body)
        self.assertIn("lease_id", body)
        self.assertNotIn("Record enough to reason about it", body)

    def test_log_template_closes_an_iteration_canonically(self):
        path = os.path.join(TEMPLATE_DIR, "LOG.template.md")
        with open(path, encoding="utf-8") as fh:
            body = fh.read()
        self.assertRegex(
            body,
            r"(?m)^## \[YYYY-MM-DD\] — Iteration \[N\] COMPLETE\b",
            "the leased releaser cannot accept a scorecard whose heading omits COMPLETE",
        )
        self.assertIn("**verified:**", body)

    def test_quickstart_copies_the_lock_writer_and_auditor(self):
        body = readme()
        self.assertIn("tools/iteration_lock.py", body)
        self.assertIn("tools/audit_lock.py", body)
        self.assertIn("tools/audit_log.py", body)
        self.assertRegex(body, r'HUB="[^"]+"')
        self.assertIn('"$HUB/LOOP/iteration_lock.py"', body)
        self.assertIn("/LOOP/.iteration.lock", body)
        for name in ("CHARTER", "LOG", "FLEET", "GOLDEN", "CAPTIONS"):
            self.assertRegex(
                body,
                rf'{name}\.template\.md.*"\$HUB/LOOP/{name}\.md"',
                f"Quickstart must install {name}.md rather than preserve the .template suffix",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
