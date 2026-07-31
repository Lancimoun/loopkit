"""A Graph of Loops: structure and guardrails outside, open-ended search inside.

Why this exists
---------------
LOOPKIT's outer loop is a pure Loop — one unit of verified work per iteration:
re-read state, pick the highest-value thing, do it, log, re-arm. That is the right
shape for an *open-ended mandate* ("maintain my work"), and it stays a Loop.

But some objectives are not open-ended — they have a **known decomposition**, and
for those a bare Loop is the wrong tool: it re-derives the structure every
iteration and can wander. The advanced pattern is a **Graph of Loops**: a Graph
holds the structure, in-memory execution state, and invariants that must never be
violated; inside specific nodes, a Loop does the open-ended part — write, test,
revise until it passes — and only then hands its output *back* to the Graph. The
Graph never writes the code; the Loop never decides the route.

The one idea that makes this safe: **every edge is gated.** A node cannot hand
back to the Graph — cannot unblock its successors — until its own exit check
passes. "The system doesn't go off the rails" stops being a hope and becomes a
mechanical property of the graph: a failing node short-circuits everything
downstream instead of letting a bad result flow on.

Two node kinds, both first-class here
-------------------------------------
  * a **worked** node runs its Loop body, then its gate verifies the result;
  * a **gated** node (`gated=True`) is one the engine must NOT run on its own —
    an authorization boundary for work like a structural production change.
    The engine reports it AWAITING and pauses the branch there. A trusted caller
    passes a reviewed node name into `authorize=` to release it. The engine
    default-denies the action; authenticating the human remains the caller's job.
    This is a scheduling boundary, not a sandbox: callbacks are trusted,
    same-process code and must not invoke a gated side effect out of band.

Node states
-----------
  PASSED    ran once and its gate passed — retained until reset; successors unblock
  FAILED    ran, gate failed — an honest stop; successors BLOCKED
  BLOCKED   an upstream node did not pass, so this one never ran
  AWAITING  gated=True and not authorized — the trusted caller owns this edge

Stdlib only. Read-only over the graph you hand it; the side effects live in the
node bodies you write.

Usage:  from tools.graph import Node, Graph    # from the repository root
        python -m unittest discover tests      # proves the engine

Part of LOOPKIT. The pattern — when to reach for a Graph and when to stay a Loop —
is written up in docs/graph-of-loops.md.
"""

from collections import namedtuple
import sys
from types import MappingProxyType


PASSED, FAILED, BLOCKED, AWAITING, PENDING = "PASSED", "FAILED", "BLOCKED", "AWAITING", "PENDING"
_PlanNode = namedtuple("_PlanNode", ("gate", "run", "deps", "gated", "why"))


def _exception_detail(exc):
    """Render a callback exception without trusting its __str__ implementation."""
    name = type(exc).__name__
    try:
        message = str(exc)
    except Exception:
        return f"raised {name} (message unavailable)"
    return f"raised {name}: {message}" if message else f"raised {name}"


class Node:
    """One node in the graph.

    gate:  () -> (ok: bool, detail: str)   the exit criterion the Graph enforces
    run:   () -> None                       the Loop body (open-ended work); may
                                            internally iterate until self-satisfied.
                                            None means "nothing to do but check".
    deps:  names of nodes that must PASS before this one may run.
    gated: True means the engine will not run() this node by default — it reports
           AWAITING until a trusted caller names it in `authorize`.
    """

    def __init__(self, name, gate, run=None, deps=(), gated=False, why=""):
        if not isinstance(name, str) or not name:
            raise ValueError("node name must be a non-empty string")
        if not callable(gate):
            raise TypeError(f"{name}: gate must be callable")
        if run is not None and not callable(run):
            raise TypeError(f"{name}: run must be callable or None")
        if type(gated) is not bool:
            raise TypeError(f"{name}: gated must be bool")
        if not isinstance(why, str):
            raise TypeError(f"{name}: why must be text")
        dependencies = list(deps)
        if any(not isinstance(dep, str) or not dep for dep in dependencies):
            raise ValueError(f"{name}: dependency names must be non-empty strings")

        self.name = name
        self.gate = gate
        self.run = run
        self.deps = list(dict.fromkeys(dependencies))
        self.gated = gated
        self.why = why


class Graph:
    def __init__(self, name):
        self.name = name
        self.nodes = {}
        self._order = None
        self._plan = None
        self._result = {}
        self._running = False

    def add(self, node):
        if self._plan is not None:
            raise RuntimeError("graph plan is sealed after execution starts")
        if node.name in self.nodes:
            raise ValueError(f"duplicate node: {node.name}")
        self.nodes[node.name] = node
        return self

    def _topo_order(self):
        """Kahn's algorithm; raises on a cycle or a missing dependency."""
        indeg = {n: 0 for n in self.nodes}
        for node in self.nodes.values():
            for d in node.deps:
                if d not in self.nodes:
                    raise ValueError(f"{node.name} depends on unknown node {d!r}")
                indeg[node.name] += 1
        ready = [n for n, d in indeg.items() if d == 0]
        order = []
        while ready:
            ready.sort()  # deterministic
            n = ready.pop(0)
            order.append(n)
            for m in self.nodes.values():
                if n in m.deps:
                    indeg[m.name] -= 1
                    if indeg[m.name] == 0:
                        ready.append(m.name)
        if len(order) != len(self.nodes):
            stuck = sorted(set(self.nodes) - set(order))
            raise ValueError(f"cycle among nodes: {stuck}")
        return order

    def _seal(self):
        """Snapshot the reviewed structure before any node callback can mutate it."""
        if self._plan is not None:
            return
        order = self._topo_order()
        self._order = tuple(order)
        plan = {
            name: _PlanNode(
                gate=self.nodes[name].gate,
                run=self.nodes[name].run,
                deps=tuple(self.nodes[name].deps),
                gated=self.nodes[name].gated,
                why=self.nodes[name].why,
            )
            for name in order
        }
        self._plan = MappingProxyType(plan)

    def _validate_authorization(self, authorize):
        if not isinstance(authorize, (set, frozenset)):
            raise TypeError("authorize must be a set or frozenset of gated node names")
        if any(type(name) is not str for name in authorize):
            raise TypeError("authorize entries must be exact string node names")

        known = set(self._plan)
        unknown = authorize - known
        if unknown:
            raise ValueError(f"authorization names unknown nodes: {sorted(unknown)}")
        non_gated = {name for name in authorize if not self._plan[name].gated}
        if non_gated:
            raise ValueError(
                f"authorization names non-gated nodes: {sorted(non_gated)}"
            )
        return set(authorize)

    def reset(self):
        """Forget execution state; the sealed structure stays unchanged."""
        if self._running:
            raise RuntimeError("cannot reset a graph while it is running")
        self._result = {}
        return self

    def run(self, authorize=frozenset()):
        """Execute or resume in dependency order. Returns {name: (state, detail)}.

        A node runs only when every dependency PASSED. A gated node not in
        `authorize` reports AWAITING and never runs. A node whose gate fails is
        FAILED. Anything downstream of a non-PASSED node is BLOCKED — the
        short-circuit is the whole point. PASSED nodes are retained between calls,
        so releasing a caller-controlled gate cannot replay completed side effects.
        Call reset() to intentionally start a fresh execution.
        """
        if self._running:
            raise RuntimeError("graph.run() is not re-entrant")
        self._seal()
        authorize = self._validate_authorization(authorize)
        plan = self._plan
        order = self._order
        prior = dict(self._result)
        result = {}
        self._running = True
        try:
            for name in order:
                node = plan[name]

                if prior.get(name, (None,))[0] == PASSED:
                    result[name] = prior[name]
                    continue

                blockers = [d for d in node.deps if result[d][0] != PASSED]
                if blockers:
                    result[name] = (BLOCKED, f"upstream not passed: {blockers}")
                    continue

                if node.gated and name not in authorize:
                    result[name] = (
                        AWAITING,
                        node.why or "needs caller authorization",
                    )
                    continue

                try:
                    if node.run is not None:
                        node.run()  # the Loop: open-ended work
                    gate_result = node.gate()
                    if (
                        not isinstance(gate_result, tuple)
                        or len(gate_result) != 2
                        or type(gate_result[0]) is not bool
                        or not isinstance(gate_result[1], str)
                    ):
                        raise TypeError(
                            "gate must return exactly (bool, detail: str)"
                        )
                    ok, detail = gate_result
                    result[name] = (PASSED, detail) if ok else (FAILED, detail)
                except Exception as exc:
                    # A node that throws is a failed node, not a graph crash.
                    result[name] = (FAILED, _exception_detail(exc))
        finally:
            self._running = False
            # Callbacks execute arbitrary user code. Restore the sealed structure
            # and prior state even if one assigned to private attributes directly.
            # A normal run replaces prior state below; an interrupted run keeps it.
            self._order = order
            self._plan = plan
            self._result = prior

        self._result = dict(result)
        return dict(result)

    @staticmethod
    def summary(result):
        counts = {}
        for state, _ in result.values():
            counts[state] = counts.get(state, 0) + 1
        done = bool(result) and all(s == PASSED for s, _ in result.values())
        return done, counts


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(__doc__.strip().splitlines()[0])
    print("Proven by tests/test_graph.py — run: python -m unittest discover tests")
    print("Pattern & when-to-use: docs/graph-of-loops.md")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
