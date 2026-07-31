# The Graph layer — a Graph of Loops

LOOPKIT's outer loop is a **Loop**: one verified unit per iteration — re-read
state, pick the highest-value thing, do it, log, re-arm. That is correct for an
**open-ended mandate** ("maintain my work") and it stays a Loop. The five files do
the rest.

Some objectives, though, are not open-ended — they have a **known decomposition**.
For those, a bare Loop is the wrong tool: it re-derives the structure every
iteration and can wander. The pattern for a bounded, structured sub-objective is a
**Graph of Loops**:

> The **Graph** owns structure, in-memory execution state, and invariants (what
> must stay true, what's done, what's next). Inside specific nodes, a **Loop** does
> the open-ended part — write, test, revise until it passes — then hands its output
> *back* to the Graph. The Graph never writes the code; the Loop never decides the
> route.

This layer is **optional** and self-contained: one stdlib file, [`tools/graph.py`](../tools/graph.py),
proven by [`tests/test_graph.py`](../tests/test_graph.py) under the same CI. You do
not need it to run LOOPKIT — reach for it only when an objective earns it.

## The one rule that makes it safe: gated edges

`graph.py` enforces a single invariant: **a node cannot hand back to the Graph —
cannot unblock its successors — until its own exit check passes.** A failing node
**short-circuits** everything downstream (`BLOCKED`, not run) instead of letting a
bad result flow on. "The system doesn't go off the rails" is therefore a
mechanical property, not a hope.

Node states: `PASSED` (gate passed once, retained until `reset()`, successors
unblock) · `FAILED` (gate failed → downstream `BLOCKED`) · `BLOCKED` (an upstream
node didn't pass, so this never ran) · `AWAITING` (a gated node the caller has not
authorized).

## A human gate is a caller-controlled node kind

A node marked `gated=True` is one the engine **will not run by default**. It reports
`AWAITING` until a trusted caller names it in the explicit `authorize` set. The
engine validates that set and default-denies the action; it does **not** authenticate
who supplied the set. The driver must populate it only from a reviewed human
approval boundary. Once released, the node's body still has to run and its
independent exit gate still has to pass.

The gate controls Graph scheduling; it is not a sandbox for hostile code.
Callbacks are trusted, same-process code. Keep a sensitive side effect inside its
gated node rather than handing its callable to another node, and put the Graph
driver behind the authenticated approval boundary.

Within one `Graph` instance, passed nodes are retained. A dry run followed by an
authorized resume therefore does not rebuild the reviewed artifact or repeat a
passed deployment. `reset()` is the explicit way to start a fresh execution. This
state is in memory; a new process creates a new execution.

## A worked example: a release pipeline

The repository ships a provider-free executable simulation at
[`examples/release_graph.py`](../examples/release_graph.py). Its "deployment"
changes only an in-memory dictionary, while the shape matches a real pipeline:
build and test run, deploy waits at the caller-controlled gate, and smoke stays
blocked behind it.

```python
from examples.release_graph import make_release_graph

# Dry run: build and test execute; the gated operation does not.
g, evidence, events = make_release_graph()
result = g.run()
#   build  PASSED,  test  PASSED,
#   deploy AWAITING (the trusted caller owns this edge),
#   smoke  BLOCKED  (nothing downstream of an un-run gate proceeds)
assert events == ["build", "test"]
assert evidence["deployed"] is False

# After a reviewed human approval, the trusted caller releases exactly one edge.
result = g.run(authorize={"deploy"})
#   passed build/test are not replayed; deploy and smoke each run once
assert events == ["build", "test", "deploy", "smoke"]
assert evidence["healthy"] is True
```

Run it with `python -m examples.release_graph`. The dry run is the point: a graph
that is *ready* and touches no caller-gated operation. If `test` had failed,
`deploy` would never reach `AWAITING` at all — it would be `BLOCKED`, and no
authorization could push a broken build to production.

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
#   gated: engine default-denies it — AWAITING until a trusted caller authorizes

g = Graph(name).add(node)
g.run(authorize=frozenset())                       # -> {name: (state, detail)}
g.reset()                                           # fresh execution, same plan
Graph.summary(result)                               # -> (done: bool, counts: dict)
```

Topological (Kahn's), dependency-gated, short-circuiting, cycle- and
missing-dependency-refusing. The reviewed plan is sealed before callbacks run;
gate results must be exactly `(bool, str)`; authorization must be an explicit set
of gated node names. Stdlib only; the side effects live in the node bodies you
write.
