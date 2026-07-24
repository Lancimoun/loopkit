# The Graph layer — a Graph of Loops

LOOPKIT's outer loop is a **Loop**: one verified unit per iteration — re-read
state, pick the highest-value thing, do it, log, re-arm. That is correct for an
**open-ended mandate** ("maintain my work") and it stays a Loop. The five files do
the rest.

Some objectives, though, are not open-ended — they have a **known decomposition**.
For those, a bare Loop is the wrong tool: it re-derives the structure every
iteration and can wander. The pattern for a bounded, structured sub-objective is a
**Graph of Loops**:

> The **Graph** owns structure, state, and invariants (what must stay true, what's
> done, what's next). Inside specific nodes, a **Loop** does the open-ended part —
> write, test, revise until it passes — then hands its output *back* to the Graph.
> The Graph never writes the code; the Loop never decides the route.

This layer is **optional** and self-contained: one stdlib file, [`tools/graph.py`](../tools/graph.py),
proven by [`tests/test_graph.py`](../tests/test_graph.py) under the same CI. You do
not need it to run LOOPKIT — reach for it only when an objective earns it.

## The one rule that makes it safe: gated edges

`graph.py` enforces a single invariant: **a node cannot hand back to the Graph —
cannot unblock its successors — until its own exit check passes.** A failing node
**short-circuits** everything downstream (`BLOCKED`, not run) instead of letting a
bad result flow on. "The system doesn't go off the rails" is therefore a
mechanical property, not a hope.

Node states: `PASSED` (gate passed → successors unblock) · `FAILED` (gate failed →
downstream `BLOCKED`) · `BLOCKED` (an upstream node didn't pass, so this never ran)
· `AWAITING` (a gated node the human hasn't authorized).

## The human gate is a first-class node kind

A node marked `gated=True` is one the engine **will not run itself** — a Human
Validation Zone. It reports `AWAITING` and pauses the branch there until the human
names it in `authorize`. This turns LOOPKIT's standing rule — *"surface it, don't
do it unprompted"* (the `CAPTIONS.md` airlock, a production deploy, anything
irreversible) — from a thing a driver must remember into a property of the graph.

## A worked example: a release pipeline

Nothing project-specific — just the shape. Build and test run themselves; the
deploy is human-gated; a smoke check gates the whole thing behind it.

```python
from graph import Node, Graph

g = Graph("release")
g.add(Node("build",  gate=lambda: (compile_ok(), "compiled")))
g.add(Node("test",   gate=lambda: (suite_green(), "suite"), deps=["build"]))
g.add(Node("deploy", gate=lambda: (True, "shipped"),
           gated=True, why="touches production", deps=["test"]))
g.add(Node("smoke",  gate=lambda: (health_ok(), "healthy"), deps=["deploy"]))

# Dry run — no authorization. The safe thing happens on its own:
result = g.run()
#   build  PASSED,  test  PASSED,
#   deploy AWAITING (the human owns this edge),
#   smoke  BLOCKED  (nothing downstream of an un-run gate proceeds)

# The human reviews, then releases exactly one edge:
result = g.run(authorize={"deploy"})
#   now deploy runs and smoke gates the result
```

The dry run is the point: a graph that is *ready* and touches *nothing*. If `test`
had failed, `deploy` would never reach `AWAITING` at all — it would be `BLOCKED`,
and no amount of authorization could push a broken build to production.

## What is a Graph, what stays a Loop

| Use a **Graph** when… | Keep it a **Loop** when… |
|---|---|
| the objective has a known decomposition | the mandate is open-ended maintenance |
| steps have real dependencies / an order that matters | the next unit is chosen by judgment from a queue |
| some steps are human-gated (a production deploy) | each iteration is independently the highest-value thing |
| you want the structure enforced, not re-derived | forcing a DAG would make it rigid |

**Do not graph-ify the outer loop.** The maintenance mandate is legitimately a
Loop. Add a Graph only for a bounded sub-objective, and run its Loop-bearing nodes
*inside* the normal iteration cadence. **Outer Loop; inner Graphs of Loops.**

## API, in one breath

```python
Node(name, gate, run=None, deps=(), gated=False, why="")
#   gate:  () -> (ok: bool, detail: str)   the exit criterion the Graph enforces
#   run:   () -> None                       the Loop body (may iterate internally)
#   deps:  names of nodes that must PASS first
#   gated: engine won't run() it — AWAITING until named in authorize=

Graph(name).add(node).run(authorize=frozenset())   # -> {name: (state, detail)}
Graph.summary(result)                                # -> (done: bool, counts: dict)
```

Topological (Kahn's), dependency-gated, short-circuiting, cycle- and
missing-dependency-refusing. Stdlib only; the side effects live in the node
bodies you write.
