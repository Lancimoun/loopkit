"""Contracts for the prose-claim auditor, plus the one that matters most:
LOOPKIT's own README must survive it.

A kit whose doctrine says "presentation is not provenance" and whose README named
identifiers nobody had checked would be the joke it warns against. The last test
here runs the auditor against this repository. It is not decorative — on its first
real run it reported three findings, two of which were the auditor's own bug.
"""

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import audit_prose_claims as apc  # noqa: E402


class DefinedNames(unittest.TestCase):
    def test_plain_assignment(self):
        self.assertIn("LIMIT", apc.defined_names("LIMIT = 3\n"))

    def test_functions_and_classes(self):
        found = apc.defined_names("def go(): pass\nclass Thing: pass\n")
        self.assertEqual(found, {"go", "Thing"})

    def test_tuple_unpacking(self):
        """The form that broke the first version. Constant blocks are routinely
        written this way, and missing it produces a false ACCUSATION rather than
        an honest 'unknown' — the more expensive direction to be wrong in."""
        found = apc.defined_names("A, B, C = 'a', 'b', 'c'\n")
        self.assertEqual(found, {"A", "B", "C"})

    def test_nested_and_starred_unpacking(self):
        found = apc.defined_names("(X, (Y, Z)), *REST = 1, (2, 3), 4\n")
        self.assertEqual(found, {"X", "Y", "Z", "REST"})

    def test_a_mention_is_not_a_definition(self):
        self.assertNotIn("GHOST", apc.defined_names("# GHOST is discussed here\n"))

    def test_unparseable_source_is_empty_not_an_exception(self):
        self.assertEqual(apc.defined_names("def broken(:\n"), set())


class Audit(unittest.TestCase):
    def setUp(self):
        body = "STATE_OK = 'ok'\ndef judge(x):\n    return STATE_OK\n"
        self.scan = (body, ["pkg/verdict.py"], apc.defined_names(body))

    def test_defined_names_pass(self):
        self.assertEqual(apc.audit("`STATE_OK` and `judge()`", self.scan), [])

    def test_invented_names_are_caught(self):
        self.assertEqual(apc.audit("the `FRESH` state", self.scan), ["FRESH"])

    def test_files_resolve_by_path_not_contents(self):
        # `verdict.py` never appears inside verdict.py.
        self.assertEqual(apc.audit("see `pkg/verdict.py`", self.scan), [])
        self.assertEqual(apc.audit("see `pkg/gone.py`", self.scan), ["pkg/gone.py"])

    def test_prose_in_backticks_is_not_flagged(self):
        # A checker that fires on ordinary emphasis gets switched off, and a
        # switched-off checker is worse than none.
        self.assertEqual(apc.audit("the `MIT` licence over `HTTP`", self.scan), [])


class LoopkitSurvivesItsOwnAuditor(unittest.TestCase):
    def test_the_readme_names_only_identifiers_that_exist(self):
        problems = apc.audit(
            (ROOT / "README.md").read_text(encoding="utf-8"),
            apc.scan_repo(str(ROOT)),
        )
        self.assertEqual(problems, [],
                         "LOOPKIT's README names code that does not exist: %s" % problems)

    def test_the_cli_runs_and_agrees(self):
        proc = subprocess.run(
            [sys.executable, "tools/audit_prose_claims.py", "README.md", "--repo", "."],
            cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
