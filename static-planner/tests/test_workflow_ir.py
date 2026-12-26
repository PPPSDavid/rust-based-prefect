"""Semantic fixtures for the internal, framework-neutral model."""

from dataclasses import FrozenInstanceError, replace

import pytest
from static_planner.core.analysis import analyze_graph
from static_planner.core.model import (
    AnalysisLimits,
    Diagnostic,
    Expansion,
    Location,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowNode,
)

CLEAN = WorkflowDefinition("d1", "clean", "task", Location(1, 1))
CALL = WorkflowNode(
    "n1", "clean", "d1", "task", "submitted", "unconditional", Expansion("single", 1)
)
EMPTY = WorkflowGraph("pipeline")
BASE = WorkflowGraph("pipeline", (CLEAN,), (CALL,))


def test_shared_definition_separate_invocations_and_large_map():
    # P01, C09. Even identical locations need not identify a logical node.
    nodes = tuple(
        replace(CALL, id=f"n{i}", location=Location(8, 5)) for i in range(1, 5)
    )
    graph = replace(
        BASE, nodes=(*nodes[:3], replace(nodes[3], expansion=Expansion("map", 3)))
    )
    result = analyze_graph(graph)
    assert result.status == "complete"
    assert result.summary is not None
    assert result.summary.resolved_task_definitions == 1
    assert result.summary.logical_nodes == 4
    assert result.summary.planned_task_invocations == 6
    with pytest.raises(FrozenInstanceError):
        setattr(graph.nodes[0], "name", "mutated")


def test_same_names_do_not_merge_definitions():
    other = replace(CLEAN, id="d2")
    result = analyze_graph(
        WorkflowGraph(
            "p", (CLEAN, other), (CALL, replace(CALL, id="n2", definition_id="d2"))
        )
    )
    assert result.summary and result.summary.resolved_task_definitions == 2


@pytest.mark.parametrize("size", [0, 500, 100_000_000, None])
def test_map_stays_compact(size):
    graph = replace(BASE, nodes=(replace(CALL, expansion=Expansion("map", size)),))
    result = analyze_graph(graph, limits=AnalysisLimits(max_graph_nodes=1))
    assert result.summary and result.summary.planned_task_invocations == size
    assert result.summary.logical_nodes == 1
    assert result.summary.unknown_cardinality_nodes == int(size is None)
    assert result.status == ("partial" if size is None else "complete")


def test_conditional_cardinality_and_identity_are_independent():
    conditional = replace(
        CALL, expansion=Expansion("map", 500), reachability="conditional"
    )
    result = analyze_graph(replace(BASE, nodes=(conditional,)))
    assert result.summary and result.summary.planned_task_invocations is None
    assert result.summary.unknown_cardinality_nodes == 0
    assert result.graph and result.graph.nodes[0].expansion.cardinality == 500
    assert result.completeness["cardinality"] == "partial"
    unknown = analyze_graph(
        WorkflowGraph("p", (), (replace(CALL, definition_id=None),))
    )
    assert unknown.completeness["identity"] == "partial"
    assert unknown.summary and unknown.summary.planned_task_invocations == 1


def test_edges_retain_separate_meanings_and_unknown_binding():
    nodes = (CALL, replace(CALL, id="n2"))
    data = WorkflowEdge("n1", "n2", "data", "unknown")
    precedence = replace(data, kind="precedence", binding="direct")
    graph = replace(BASE, nodes=nodes, edges=(data, data, precedence))
    result = analyze_graph(graph)
    assert result.summary and result.summary.edge_count == 2
    assert result.completeness["dependencies"] == "complete"
    assert result.completeness["instance_binding"] == "partial"
    assert result.status == "partial"
    only_data = analyze_graph(replace(graph, edges=(data,)))
    assert only_data.graph and only_data.graph.edges == (data,)


def test_unknown_structure_invalidates_total_but_empty_graph_is_zero():
    empty = analyze_graph(EMPTY)
    assert empty.summary and empty.summary.planned_task_invocations == 0
    warning = Diagnostic("UNSUPPORTED_SYNTAX", "Loop truncated", ("structure",))
    result = analyze_graph(BASE, diagnostics=(warning,))
    assert result.summary and result.summary.planned_task_invocations is None
    assert result.completeness["cardinality"] == "partial"


@pytest.mark.parametrize(
    "bad",
    [
        replace(BASE, nodes=(CALL, CALL)),
        replace(BASE, definitions=(CLEAN, CLEAN)),
        replace(BASE, definitions=()),
        replace(BASE, definitions=(replace(CLEAN, kind="workflow"),)),
        replace(BASE, edges=(WorkflowEdge("n1", "missing", "data", "direct"),)),
        replace(BASE, edges=(WorkflowEdge("n1", "n1", "precedence", "direct"),)),
        replace(BASE, nodes=(replace(CALL, expansion=Expansion("map", -1)),)),
        replace(BASE, nodes=(replace(CALL, expansion=Expansion("map", True)),)),
        replace(BASE, nodes=(replace(CALL, expansion=Expansion("single", 0)),)),
        replace(BASE, nodes=(replace(CALL, expansion=Expansion("map", 2**53)),)),
        replace(BASE, nodes=(replace(CALL, location=Location(1, 0)),)),
    ],
)
def test_invalid_graph_fails_closed(bad):
    result = analyze_graph(bad)
    assert result.status == "error"
    assert result.summary is result.graph is None
    assert result.diagnostics[0].code == "INVALID_GRAPH"


def test_budget_never_presents_truncation_as_a_complete_graph():
    result = analyze_graph(BASE, limits=AnalysisLimits(max_graph_nodes=0))
    assert result.status == "error"
    assert result.diagnostics[0].code == "ANALYSIS_LIMIT_EXCEEDED"


@pytest.mark.parametrize(
    "binding,left,right",
    [("pairwise", 2, 3), ("direct", 1, 2), ("broadcast", 2, 3), ("collect", 3, 2)],
)
def test_binding_must_be_possible_for_known_sizes(binding, left, right):
    graph = replace(
        BASE,
        nodes=(
            replace(CALL, expansion=Expansion("map", left)),
            replace(CALL, id="n2", expansion=Expansion("map", right)),
        ),
        edges=(WorkflowEdge("n1", "n2", "data", binding),),
    )
    assert analyze_graph(graph).status == "error"


def test_overflow_of_valid_sizes_and_unexpanded_subflow():
    big = replace(CALL, expansion=Expansion("cross_product", 2**53 - 1))
    result = analyze_graph(replace(BASE, nodes=(big, replace(CALL, id="n2"))))
    assert result.summary and result.summary.planned_task_invocations is None
    assert result.diagnostics[0].code == "TOTAL_OUT_OF_RANGE"
    opaque = analyze_graph(
        WorkflowGraph("p", (), (replace(CALL, definition_id=None, kind="workflow"),))
    )
    assert opaque.summary and opaque.summary.planned_task_invocations is None


def test_precedence_cycle_rejected_and_edge_budget_before_deduplication():
    edge = WorkflowEdge("n1", "n2", "precedence", "direct")
    pair = replace(BASE, nodes=(CALL, replace(CALL, id="n2")))
    cycle = replace(pair, edges=(edge, replace(edge, source="n2", target="n1")))
    assert analyze_graph(cycle).status == "error"
    oversized = replace(pair, edges=(edge, edge))
    assert (
        analyze_graph(oversized, limits=AnalysisLimits(max_graph_edges=1))
        .diagnostics[0]
        .code
        == "ANALYSIS_LIMIT_EXCEEDED"
    )


def test_unresolved_invocation_retains_known_count():
    result = analyze_graph(replace(BASE, nodes=(replace(CALL, invocation="unknown"),)))
    assert result.completeness["dependencies"] == "partial"
    assert result.completeness["instance_binding"] == "partial"
    assert result.summary and result.summary.planned_task_invocations == 1


def test_data_self_edge_does_not_model_loop_carried_dependencies():
    edge = WorkflowEdge("n1", "n1", "data", "direct")
    assert analyze_graph(replace(BASE, edges=(edge,))).status == "error"


def test_duplicate_edges_and_diagnostic_dimensions_are_canonical():
    first = WorkflowEdge("n1", "n2", "data", "direct", Location(2, 1))
    later = replace(first, location=Location(3, 1))
    graph = replace(BASE, nodes=(CALL, replace(CALL, id="n2")), edges=(later, first))
    diag = Diagnostic("MISSING", "Incomplete.", ("identity", "structure"))
    result = analyze_graph(
        graph, diagnostics=(diag, replace(diag, affects=("structure", "identity")))
    )
    assert result.graph and result.graph.edges == (first,)
    assert len(result.diagnostics) == 1


def test_error_diagnostics_reject_blank_node_reference():
    graph = replace(BASE, nodes=(replace(CALL, id=""),))
    diag = Diagnostic("BAD_NODE", "Malformed.", ("structure",), "error", node_id="")
    result = analyze_graph(graph, diagnostics=(diag,))
    assert result.diagnostics[0].code == "INVALID_GRAPH"


def test_collect_from_empty_map_can_still_invoke_consumer():
    graph = replace(
        BASE,
        nodes=(replace(CALL, expansion=Expansion("map", 0)), replace(CALL, id="n2")),
        edges=(WorkflowEdge("n1", "n2", "data", "collect"),),
    )
    result = analyze_graph(graph)
    assert result.status == "complete"
    assert result.summary and result.summary.planned_task_invocations == 1
