"""CI contracts for LOOPKIT's code-and-doctrine release gate."""

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


class WorkflowContract(unittest.TestCase):
    def test_workflow_is_least_privilege_and_uses_supported_action_majors(self):
        self.assertIn("permissions:\n  contents: read", WORKFLOW)
        self.assertIn("actions/checkout@v7", WORKFLOW)
        self.assertIn("actions/setup-python@v7", WORKFLOW)

    def test_ci_exercises_the_advertised_python_floor(self):
        self.assertIn('os: [ubuntu-latest, windows-latest]', WORKFLOW)
        self.assertIn("runs-on: ${{ matrix.os }}", WORKFLOW)
        self.assertIn('python-version: ["3.11", "3.12"]', WORKFLOW)
        self.assertIn("python-version: ${{ matrix.python-version }}", WORKFLOW)

    def test_ci_runs_the_complete_stdlib_suite_and_describes_the_product_truthfully(self):
        self.assertIn("python -m unittest discover tests -v", WORKFLOW)
        self.assertNotIn("ships no code", WORKFLOW)


if __name__ == "__main__":
    unittest.main(verbosity=2)
