"""Contract tests for the executable release-graph example."""

import unittest

from examples.release_graph import make_release_graph
from tools.graph import AWAITING, BLOCKED, FAILED, PASSED


class ReleaseExample(unittest.TestCase):
    def test_dry_run_stops_before_the_caller_controlled_gate(self):
        graph, evidence, events = make_release_graph()
        result = graph.run()

        self.assertEqual(result["build"][0], PASSED)
        self.assertEqual(result["test"][0], PASSED)
        self.assertEqual(result["deploy"][0], AWAITING)
        self.assertEqual(result["smoke"][0], BLOCKED)
        self.assertFalse(evidence["deployed"])
        self.assertEqual(events, ["build", "test"])

    def test_authorization_resumes_without_rebuilding_and_runs_each_step_once(self):
        graph, evidence, events = make_release_graph()
        graph.run()
        result = graph.run(authorize={"deploy"})

        self.assertTrue(all(state == PASSED for state, _ in result.values()))
        self.assertTrue(evidence["healthy"])
        self.assertEqual(events, ["build", "test", "deploy", "smoke"])

        graph.run(authorize={"deploy"})
        self.assertEqual(events, ["build", "test", "deploy", "smoke"])

    def test_failed_tests_block_deploy_even_when_authorized(self):
        graph, evidence, events = make_release_graph(test_passes=False)
        result = graph.run(authorize={"deploy"})

        self.assertEqual(result["test"][0], FAILED)
        self.assertEqual(result["deploy"][0], BLOCKED)
        self.assertEqual(result["smoke"][0], BLOCKED)
        self.assertFalse(evidence["deployed"])
        self.assertEqual(events, ["build", "test"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
