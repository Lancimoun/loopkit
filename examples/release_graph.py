"""Executable, provider-free Graph-of-Loops release example.

Run from the repository root:

    python -m examples.release_graph

The "deploy" below changes only an in-memory evidence dictionary. It exists to
prove the authorization and resume semantics without touching a real service.
"""

from tools.graph import AWAITING, BLOCKED, Graph, Node


def make_release_graph(test_passes=True):
    """Return (graph, evidence, events) for a deterministic release simulation."""
    evidence = {
        "compiled": False,
        "suite_green": False,
        "deployed": False,
        "healthy": False,
    }
    events = []

    def build():
        events.append("build")
        evidence["compiled"] = True

    def test():
        events.append("test")
        evidence["suite_green"] = evidence["compiled"] and test_passes

    def deploy():
        events.append("deploy")
        evidence["deployed"] = evidence["suite_green"]

    def smoke():
        events.append("smoke")
        evidence["healthy"] = evidence["deployed"]

    graph = Graph("release")
    graph.add(Node(
        "build",
        run=build,
        gate=lambda: (evidence["compiled"], "compiled"),
    ))
    graph.add(Node(
        "test",
        run=test,
        gate=lambda: (evidence["suite_green"], "suite green"),
        deps=["build"],
    ))
    graph.add(Node(
        "deploy",
        run=deploy,
        gate=lambda: (evidence["deployed"], "deployment visible"),
        deps=["test"],
        gated=True,
        why="trusted caller must supply reviewed human approval",
    ))
    graph.add(Node(
        "smoke",
        run=smoke,
        gate=lambda: (evidence["healthy"], "healthy"),
        deps=["deploy"],
    ))
    return graph, evidence, events


def main():
    graph, _, events = make_release_graph()
    result = graph.run()
    for name, (state, detail) in result.items():
        print(f"{name:>6}  {state:<8}  {detail}")
    print(f"events: {events}")
    return 0 if (
        result["deploy"][0] == AWAITING
        and result["smoke"][0] == BLOCKED
        and events == ["build", "test"]
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
