"""A Graph of Loops: structure and guardrails outside, open-ended search inside.

Why this exists
---------------
LOOPKIT's outer loop is a pure Loop — one unit of verified work per iteration:
re-read state, pick the highest-value thing, do it, log, re-arm. That is the right
shape for an *open-ended mandate* ("maintain my work"), and it stays a Loop.

But some objectives are not open-ended — they have a **known decomposition**, and
for those a bare Loop is the wrong tool: it re-derives the structure every
iteration and can wander. The advanced pattern is a **Graph of Loops**: a Graph
holds the structure, the state, and the invariants that must never be violated;
inside specific nodes, a Loop does the open-ended part — write, test, revise until
it passes — and only then hands its output *back* to the Graph. The Graph never
writes the code; the Loop never decides the route.

The one idea that makes this safe: **every edge is gated.** A node cannot hand
back to the Graph — cannot unblock its successors — until its own exit check
passes. "The system doesn't go off the rails" stops being a hope and becomes a
mechanical property of the graph: a failing node short-circuits everything
downstream instead of letting a bad result flow on.

Two node kinds, both first-class here
-------------------------------------
  * a **worked** node runs its Loop body, then its gate verifies the result;
  * a **gated** node (`gated=True`) is one the engine must NOT run on its own —
    a Human Validation Zone, like a structural change to a live production system.
    The engine reports it AWAITING and pauses the branch there. This makes the
    loop's standing rule ("surface it, don't do it unprompted") a property of the
    graph, not a thing a driver has to remember. The human passes the node's name
    into `authorize=` to release it.

Node states
-----------
  PASSED    ran (or was authorized+ran) and its gate passed — successors unblock
  FAILED    ran, gate failed — an honest stop; successors BLOCKED
  BLOCKED   an upstream node did not pass, so this one never ran
  AWAITING  gated=True and not authorized — the human owns this edge

Stdlib only. Read-only over the graph you hand it; the side effects live in the
node bodies you write.

Usage:  from graph import Node, Graph          # with tools/ on sys.path
        python -m unittest discover tests      # proves the engine

Part of LOOPKIT. The pattern — when to reach for a Graph and when to stay a Loop —
is written up in docs/graph-of-loops.md.
"""

import sys


PASSED, FAILED, BLOCKED, AWAITING, PENDING = "PASSED", "FAILED", "BLOCKED", "AWAITING", "PENDING"


class Node:
    """One node in the graph.

    gate:  () -> (ok: bool, detail: str)   the exit criterion the Graph enforces
    run:   () -> None                       the Loop body (open-ended work); may
                                            internally iterate until self-satisfied.
                                            None means "nothing to do but check".
    deps:  names of nodes that must PASS before this one may run.
    gated: True means the engine will not run() this node itself — it reports
           AWAITING until the human names it in `authorize`.
    """

    def __init__(self, name, gate, run=None, deps=(), gated=False, why=""):
        self.name = name
        self.gate = gate
        self.run = run
        self.deps = list(deps)
        self.gated = gated
        self.why = why


class Graph:
    def __init__(self, name):
        self.name = name
        self.nodes = {}

    def add(self, node):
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

    def run(self, authorize=frozenset()):
        """Execute in dependency order with gated edges. Returns {name: (state, detail)}.

        A node runs only when every dependency PASSED. A gated node not in
        `authorize` reports AWAITING and never runs. A node whose gate fails is
        FAILED. Anything downstream of a non-PASSED node is BLOCKED — the
        short-circuit is the whole point.
        """
        authorize = set(authorize)
        result = {}
        for name in self._topo_order():
            node = self.nodes[name]

            blockers = [d for d in node.deps if result[d][0] != PASSED]
            if blockers:
                result[name] = (BLOCKED, f"upstream not passed: {blockers}")
                continue

            if node.gated and name not in authorize:
                result[name] = (AWAITING, node.why or "needs human authorization")
                continue

            try:
                if node.run is not None:
                    node.run()  # the Loop: open-ended work, may iterate internally
                ok, detail = node.gate()
            except Exception as exc:  # a node that throws is a failed node, not a crash
                result[name] = (FAILED, f"raised {type(exc).__name__}: {exc}")
                continue
            result[name] = (PASSED, detail) if ok else (FAILED, detail)

        return result

    @staticmethod
    def summary(result):
        counts = {}
        for state, _ in result.values():
            counts[state] = counts.get(state, 0) + 1
        done = all(s == PASSED for s, _ in result.values())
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
