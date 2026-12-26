"""A tiny third adapter, independent of Python syntax and the two runtimes."""

import json

from static_planner.adapters.protocol import ParseResult, WorkflowAdapter
from static_planner.contracts.analysis import Source, to_report
from static_planner.core.analysis import analyze_graph
from static_planner.core.model import (
    AnalysisLimits,
    Expansion,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowNode,
)


class ExampleAdapter:
    def parse(
        self, source: str, *, entrypoint: str | None, limits: AnalysisLimits
    ) -> ParseResult:
        steps = json.loads(source)["steps"]
        return ParseResult(
            WorkflowGraph(
                entrypoint or "pipeline",
                tuple(WorkflowDefinition(name, name, "task") for name in steps),
                tuple(
                    WorkflowNode(
                        name,
                        name,
                        name,
                        "task",
                        "declarative",
                        "unconditional",
                        Expansion("single", 1),
                    )
                    for name in steps
                ),
                tuple(
                    WorkflowEdge(dep, name, "precedence", "direct")
                    for name in steps
                    for dep in steps[name]
                ),
            )
        )


def test_adapter_to_contract():
    adapter: WorkflowAdapter = ExampleAdapter()
    limits = AnalysisLimits()
    parsed = adapter.parse(
        '{"steps":{"extract":[],"clean":["extract"],"save":["clean"]}}',
        entrypoint=None,
        limits=limits,
    )
    result = analyze_graph(parsed.graph, diagnostics=parsed.diagnostics, limits=limits)
    report = to_report(result, Source("json", "example"))
    assert report["status"] == "complete"
    assert report["summary"] == dict(
        resolved_task_definitions=3,
        logical_nodes=3,
        edge_count=2,
        planned_task_invocations=3,
        unknown_cardinality_nodes=0,
    )
    assert report["graph"]["edges"][0] == {
        "from": "extract",
        "to": "clean",
        "binding": "direct",
        "kind": "precedence",
        "location": None,
    }


def test_adapter_result_snapshots_diagnostics():
    assert ParseResult(None, json.loads("[]")).diagnostics == ()
