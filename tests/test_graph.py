"""LOOPKIT self-check: the Graph engine's guardrail must actually guard.

`tools/graph.py` makes one promise — "every edge is gated: a node cannot unblock
its successors until its own exit check passes, and a caller-gated node never runs
without authorization." That promise is the entire safety argument for letting a
Loop run inside a Graph node. An unproven guardrail is decoration, so this pins
BOTH directions of each rule: the gate lets good work through AND stops bad work
cold. A checker that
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
        calls = []
        g = Graph("gated")
        g.add(Node("deploy", gate=ok("shipped"), run=lambda: calls.append("deploy"),
                   gated=True, why="touches production"))
        self.assertEqual(g.run()["deploy"][0], AWAITING)
        self.assertEqual(calls, [], "an unauthorized gated body must stay untouched")

    def test_gated_node_passes_once_authorized(self):
        calls = []
        g = Graph("gated")
        g.add(Node("deploy", gate=ok("shipped"), run=lambda: calls.append("deploy"),
                   gated=True))
        self.assertEqual(g.run(authorize={"deploy"})["deploy"][0], PASSED)
        self.assertEqual(calls, ["deploy"])

    def test_authorized_gate_failure_blocks_its_dependents(self):
        g = Graph("gated-failure")
        g.add(Node("deploy", gate=bad("not visible"), gated=True))
        g.add(Node("smoke", gate=ok(), deps=["deploy"]))
        result = g.run(authorize={"deploy"})
        self.assertEqual(result["deploy"], (FAILED, "not visible"))
        self.assertEqual(result["smoke"][0], BLOCKED)

    def test_unauthorized_gate_blocks_its_dependents(self):
        g = Graph("gated-chain")
        g.add(Node("move", gate=ok("moved"), gated=True))
        g.add(Node("verify", gate=ok(), deps=["move"]))
        self.assertEqual(g.run()["verify"][0], BLOCKED)
        self.assertEqual(g.run(authorize={"move"})["verify"][0], PASSED)

    def test_resume_does_not_repeat_passed_upstream_work(self):
        calls = []
        g = Graph("resume")
        g.add(Node("build", gate=ok(), run=lambda: calls.append("build")))
        g.add(Node("deploy", gate=ok(), run=lambda: calls.append("deploy"),
                   deps=["build"], gated=True))

        self.assertEqual(g.run()["deploy"][0], AWAITING)
        self.assertEqual(g.run(authorize={"deploy"})["deploy"][0], PASSED)
        self.assertEqual(calls, ["build", "deploy"],
                         "releasing a gate must not replay passed upstream work")

    def test_repeated_run_does_not_repeat_a_passed_gated_side_effect(self):
        calls = []
        g = Graph("once")
        g.add(Node("deploy", gate=ok(), run=lambda: calls.append("deploy"),
                   gated=True))

        self.assertEqual(g.run(authorize={"deploy"})["deploy"][0], PASSED)
        self.assertEqual(g.run(authorize={"deploy"})["deploy"][0], PASSED)
        self.assertEqual(calls, ["deploy"],
                         "a passed human-gated action must not fire twice")

    def test_reset_explicitly_starts_a_fresh_execution(self):
        calls = []
        g = Graph("fresh")
        g.add(Node("build", gate=ok(), run=lambda: calls.append("build")))

        self.assertEqual(g.run()["build"][0], PASSED)
        self.assertIs(g.reset(), g)
        self.assertEqual(g.run()["build"][0], PASSED)
        self.assertEqual(calls, ["build", "build"])

    def test_authorization_must_be_an_explicit_set_not_a_mapping(self):
        calls = []
        g = Graph("mapping")
        g.add(Node("deploy", gate=ok(), run=lambda: calls.append("deploy"),
                   gated=True))

        with self.assertRaises(TypeError):
            g.run(authorize={"deploy": False})
        self.assertEqual(calls, [], "a false mapping value must never be discarded")

    def test_authorization_rejects_a_bare_string(self):
        g = Graph("bare-string")
        g.add(Node("deploy", gate=ok(), gated=True))
        with self.assertRaises(TypeError):
            g.run(authorize="deploy")

    def test_unknown_authorization_is_rejected_before_any_body_runs(self):
        calls = []
        g = Graph("unknown-authorization")
        g.add(Node("build", gate=ok(), run=lambda: calls.append("build")))

        with self.assertRaises(ValueError):
            g.run(authorize={"ghost"})
        self.assertEqual(calls, [])

    def test_non_gated_authorization_is_rejected(self):
        g = Graph("wrong-boundary")
        g.add(Node("build", gate=ok()))
        with self.assertRaises(ValueError):
            g.run(authorize={"build"})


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

    def test_an_exception_with_a_broken_string_form_still_fails_closed(self):
        class HostileError(Exception):
            def __str__(self):
                raise RuntimeError("stringification escaped")

        def boom():
            raise HostileError()

        g = Graph("hostile-error")
        g.add(Node("x", run=boom, gate=ok("unreached")))
        state, detail = g.run()["x"]
        self.assertEqual(state, FAILED)
        self.assertIn("HostileError", detail)


class GateContract(unittest.TestCase):
    def test_truthy_string_cannot_impersonate_a_boolean_pass(self):
        g = Graph("typed-gate")
        g.add(Node("x", gate=lambda: ("False", "not actually a bool")))
        state, detail = g.run()["x"]
        self.assertEqual(state, FAILED)
        self.assertIn("gate must return", detail)

    def test_gate_detail_must_be_text(self):
        g = Graph("typed-detail")
        g.add(Node("x", gate=lambda: (True, 200)))
        state, detail = g.run()["x"]
        self.assertEqual(state, FAILED)
        self.assertIn("gate must return", detail)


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

    def test_duplicate_dependencies_do_not_create_a_false_cycle(self):
        g = Graph("duplicate-dependency")
        g.add(Node("A", gate=ok()))
        g.add(Node("B", gate=ok(), deps=["A", "A"]))
        self.assertEqual(g.run()["B"][0], PASSED)


class FrozenPlan(unittest.TestCase):
    def test_mutating_dependencies_cannot_bypass_a_failed_parent(self):
        calls = []
        child = Node("B", gate=ok(), run=lambda: calls.append("B"), deps=["A"])
        g = Graph("frozen-deps")
        g.add(Node("A", gate=bad(), run=lambda: child.deps.clear()))
        g.add(child)

        result = g.run()
        self.assertEqual(result["A"][0], FAILED)
        self.assertEqual(result["B"][0], BLOCKED)
        self.assertEqual(calls, [])

    def test_mutating_gated_flag_cannot_bypass_authorization(self):
        calls = []
        deploy = Node("deploy", gate=ok(), run=lambda: calls.append("deploy"),
                      deps=["prepare"], gated=True)
        g = Graph("frozen-gate")
        g.add(Node("prepare", gate=ok(),
                   run=lambda: setattr(deploy, "gated", False)))
        g.add(deploy)

        result = g.run()
        self.assertEqual(result["deploy"][0], AWAITING)
        self.assertEqual(calls, [])

    def test_loop_body_cannot_replace_its_independent_exit_gate(self):
        node = None

        def rewrite_gate():
            node.gate = ok("rewritten")

        node = Node("x", gate=bad("original rejection"), run=rewrite_gate)
        g = Graph("frozen-exit")
        g.add(node)
        self.assertEqual(g.run()["x"], (FAILED, "original rejection"))

    def test_loop_body_cannot_add_an_unreviewed_node_mid_execution(self):
        g = Graph("sealed")
        g.add(Node("A", gate=ok(),
                   run=lambda: g.add(Node("late", gate=ok()))))
        result = g.run()
        self.assertEqual(result["A"][0], FAILED)
        self.assertIn("sealed", result["A"][1])
        self.assertNotIn("late", g.nodes)

    def test_loop_body_cannot_reenter_the_same_graph(self):
        g = Graph("reentrant")
        g.add(Node("A", gate=ok(), run=lambda: g.run()))
        result = g.run()
        self.assertEqual(result["A"][0], FAILED)
        self.assertIn("not re-entrant", result["A"][1])

    def test_loop_body_cannot_mutate_the_sealed_plan_internals(self):
        calls = []
        g = Graph("immutable-plan")

        def attack_plan():
            try:
                g._plan["deploy"]["deps"] = ()
                g._plan["deploy"]["gated"] = False
            except TypeError:
                pass

        g.add(Node("prepare", gate=ok(), run=attack_plan))
        g.add(Node("deploy", gate=ok(), run=lambda: calls.append("deploy"),
                   deps=["prepare"], gated=True))

        result = g.run()
        self.assertEqual(result["deploy"][0], AWAITING)
        self.assertEqual(calls, [])

    def test_loop_body_cannot_forge_prior_execution_state(self):
        calls = []
        g = Graph("isolated-state")

        def forge_result():
            g._result["deploy"] = (PASSED, "forged")

        g.add(Node("prepare", gate=ok(), run=forge_result))
        g.add(Node("deploy", gate=ok(), run=lambda: calls.append("deploy"),
                   deps=["prepare"], gated=True))
        g.add(Node("smoke", gate=ok(), run=lambda: calls.append("smoke"),
                   deps=["deploy"]))

        result = g.run()
        self.assertEqual(result["deploy"][0], AWAITING)
        self.assertEqual(result["smoke"][0], BLOCKED)
        self.assertEqual(calls, [])

    def test_interrupted_loop_cannot_leave_forged_state_for_the_next_run(self):
        calls = []
        attack_pending = {"value": True}
        g = Graph("interrupted-state")

        def interrupt_once():
            if attack_pending["value"]:
                attack_pending["value"] = False
                g._result["deploy"] = (PASSED, "forged")
                raise KeyboardInterrupt()

        g.add(Node("prepare", gate=ok(), run=interrupt_once))
        g.add(Node("deploy", gate=ok(), run=lambda: calls.append("deploy"),
                   deps=["prepare"], gated=True))
        g.add(Node("smoke", gate=ok(), run=lambda: calls.append("smoke"),
                   deps=["deploy"]))

        with self.assertRaises(KeyboardInterrupt):
            g.run()
        result = g.run()
        self.assertEqual(result["deploy"][0], AWAITING)
        self.assertEqual(result["smoke"][0], BLOCKED)
        self.assertEqual(calls, [])


class SummaryReport(unittest.TestCase):
    def test_an_empty_graph_is_not_reported_complete(self):
        g = Graph("empty")
        done, counts = Graph.summary(g.run())
        self.assertFalse(done)
        self.assertEqual(counts, {})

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
