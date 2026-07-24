"""LOOPKIT self-check: the Graph engine's guardrail must actually guard.

`tools/graph.py` makes one promise — "every edge is gated: a node cannot unblock
its successors until its own exit check passes, and a human-gated node never runs
itself." That promise is the entire safety argument for letting a Loop run inside
a Graph node. An unproven guardrail is decoration, so this pins BOTH directions of
each rule: the gate lets good work through AND stops bad work cold. A checker that
only shows it passes clean graphs cannot tell you it also short-circuits a failing
one — and that second half is the whole reason the engine exists.

Stdlib only, no network, no install -- same guarantee the templates make.
"""

import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))

from graph import Node, Graph, PASSED, FAILED, BLOCKED, AWAITING  # noqa: E402


def ok(detail="ok"):
    return lambda: (True, detail)


def bad(detail="boom"):
    return lambda: (False, detail)


class GatedEdge(unittest.TestCase):
    def test_clean_chain_all_pass(self):
        g = Graph("chain")
        g.add(Node("A", gate=ok())).add(Node("B", gate=ok(), deps=["A"]))
        g.add(Node("C", gate=ok(), deps=["B"]))
        r = g.run()
        self.assertTrue(all(s == PASSED for s, _ in r.values()))

    def test_upstream_failure_short_circuits_downstream(self):
        g = Graph("fail")
        g.add(Node("A", gate=bad())).add(Node("B", gate=ok(), deps=["A"]))
        g.add(Node("C", gate=ok(), deps=["B"]))
        r = g.run()
        self.assertEqual(r["A"][0], FAILED)
        self.assertEqual(r["B"][0], BLOCKED, "downstream of a failure must not run")
        self.assertEqual(r["C"][0], BLOCKED)

    def test_blocked_nodes_run_body_never_fires(self):
        ran = {"B": False}
        g = Graph("noexec")
        g.add(Node("A", gate=bad()))
        g.add(Node("B", gate=ok(), run=lambda: ran.__setitem__("B", True), deps=["A"]))
        g.run()
        self.assertFalse(ran["B"], "a blocked node's side effect must not happen")


class HumanGate(unittest.TestCase):
    def test_gated_node_awaits_without_authorization(self):
        g = Graph("gated")
        g.add(Node("deploy", gate=ok("shipped"), gated=True, why="touches production"))
        self.assertEqual(g.run()["deploy"][0], AWAITING)

    def test_gated_node_passes_once_authorized(self):
        g = Graph("gated")
        g.add(Node("deploy", gate=ok("shipped"), gated=True))
        self.assertEqual(g.run(authorize={"deploy"})["deploy"][0], PASSED)

    def test_unauthorized_gate_blocks_its_dependents(self):
        g = Graph("gated-chain")
        g.add(Node("move", gate=ok("moved"), gated=True))
        g.add(Node("verify", gate=ok(), deps=["move"]))
        self.assertEqual(g.run()["verify"][0], BLOCKED)
        self.assertEqual(g.run(authorize={"move"})["verify"][0], PASSED)


class InnerLoop(unittest.TestCase):
    def test_run_body_iterates_then_gate_accepts(self):
        # The node's run() is the Loop: it revises until self-satisfied, THEN the
        # Graph's gate independently decides whether to accept the handoff.
        state = {"tries": 0}

        def body():
            while state["tries"] < 3:
                state["tries"] += 1

        g = Graph("inner")
        g.add(Node("solve", run=body, gate=lambda: (state["tries"] == 3, f"tries={state['tries']}")))
        self.assertEqual(g.run()["solve"][0], PASSED)

    def test_a_throwing_node_is_failed_not_a_crash(self):
        def boom():
            raise RuntimeError("kaboom")

        g = Graph("throw")
        g.add(Node("x", run=boom, gate=ok("unreached")))
        self.assertEqual(g.run()["x"][0], FAILED, "the engine must survive a node that raises")


class Structure(unittest.TestCase):
    def test_cycle_is_refused(self):
        g = Graph("cycle")
        g.add(Node("A", gate=ok(), deps=["B"])).add(Node("B", gate=ok(), deps=["A"]))
        with self.assertRaises(ValueError):
            g.run()

    def test_missing_dependency_is_refused(self):
        g = Graph("missing")
        g.add(Node("A", gate=ok(), deps=["ghost"]))
        with self.assertRaises(ValueError):
            g.run()

    def test_duplicate_node_is_refused(self):
        g = Graph("dup")
        g.add(Node("A", gate=ok()))
        with self.assertRaises(ValueError):
            g.add(Node("A", gate=ok()))

    def test_diamond_waits_for_both_parents(self):
        order = []
        g = Graph("diamond")
        g.add(Node("A", gate=ok(), run=lambda: order.append("A")))
        g.add(Node("B", gate=ok(), run=lambda: order.append("B"), deps=["A"]))
        g.add(Node("C", gate=ok(), run=lambda: order.append("C"), deps=["A"]))
        g.add(Node("D", gate=ok(), run=lambda: order.append("D"), deps=["B", "C"]))
        g.run()
        self.assertLess(order.index("A"), order.index("B"))
        self.assertLess(order.index("A"), order.index("C"))
        self.assertGreater(order.index("D"), order.index("B"))
        self.assertGreater(order.index("D"), order.index("C"))


class SummaryReport(unittest.TestCase):
    def test_summary_counts_and_done_flag(self):
        g = Graph("mix")
        g.add(Node("A", gate=ok()))
        g.add(Node("B", gate=bad(), deps=["A"]))
        done, counts = Graph.summary(g.run())
        self.assertFalse(done, "a graph with a FAILED node is not done")
        self.assertEqual(counts.get(PASSED), 1)
        self.assertEqual(counts.get(FAILED), 1)

    def test_all_passed_reports_done(self):
        g = Graph("clean")
        g.add(Node("A", gate=ok())).add(Node("B", gate=ok(), deps=["A"]))
        done, counts = Graph.summary(g.run())
        self.assertTrue(done)
        self.assertEqual(counts.get(PASSED), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
