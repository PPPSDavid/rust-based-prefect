"""Conservative summaries over a finite static plan. Never expand mapped instances."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Literal

from .model import (
    DIMENSIONS,
    MAX_INTEGER,
    AnalysisLimits,
    Diagnostic,
    Dimension,
    WorkflowGraph,
)
from .validation import normalize, validate_diagnostics


@dataclass(frozen=True, slots=True)
class Summary:
    resolved_task_definitions: int
    logical_nodes: int
    edge_count: int
    planned_task_invocations: int | None
    unknown_cardinality_nodes: int


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    status: Literal["complete", "partial", "error"]
    graph: WorkflowGraph | None
    summary: Summary | None
    completeness: Mapping[Dimension, str]
    diagnostics: tuple[Diagnostic, ...]


def _ordered(items: tuple[Diagnostic, ...]) -> tuple[Diagnostic, ...]:
    normalized = {
        replace(item, affects=tuple(dim for dim in DIMENSIONS if dim in item.affects))
        for item in items
    }
    return tuple(
        sorted(
            normalized,
            key=lambda d: (
                d.location.sort_key() if d.location else ("", 0, 0),
                d.code,
                d.node_id or "",
                d.message,
                d.severity,
                d.affects,
            ),
        )
    )


def _error(code: str, message: str) -> AnalysisResult:
    return _failure((Diagnostic(code, message, DIMENSIONS, "error"),))


def _failure(items: tuple[Diagnostic, ...]) -> AnalysisResult:
    return AnalysisResult(
        "error",
        None,
        None,
        MappingProxyType(dict.fromkeys(DIMENSIONS, "unknown")),
        _ordered(items),
    )


def _uncertainty(graph: WorkflowGraph) -> Iterator[Diagnostic]:
    for node in graph.nodes:
        if node.definition_id is None and node.kind in ("task", "workflow"):
            yield Diagnostic(
                "UNRESOLVED_DEFINITION",
                "Definition identity is unknown.",
                ("identity",),
                node_id=node.id,
                location=node.location,
            )
        if node.kind == "unknown":
            yield Diagnostic(
                "UNRESOLVED_TASK",
                "Operation kind is unknown.",
                DIMENSIONS,
                node_id=node.id,
                location=node.location,
            )
        if node.kind == "workflow":
            yield Diagnostic(
                "OPAQUE_WORKFLOW",
                "Nested tasks have not been expanded.",
                ("cardinality",),
                node_id=node.id,
                location=node.location,
            )
        if node.invocation == "unknown":
            yield Diagnostic(
                "UNKNOWN_INVOCATION",
                "Invocation ordering is unknown.",
                ("dependencies",),
                node_id=node.id,
                location=node.location,
            )
        if node.reachability != "unconditional":
            yield Diagnostic(
                "DYNAMIC_CONTROL_FLOW",
                "Invocation depends on control flow.",
                ("cardinality",),
                node_id=node.id,
                location=node.location,
            )
        if node.repetitions is None:
            yield Diagnostic(
                "UNKNOWN_REPETITIONS",
                "Number of visits to this site is unknown.",
                ("cardinality",),
                node_id=node.id,
                location=node.location,
            )
        if node.expansion.cardinality is None:
            yield Diagnostic(
                "UNKNOWN_CARDINALITY",
                "Expansion size is unknown.",
                ("cardinality",),
                node_id=node.id,
                location=node.location,
            )
        if node.expansion.strategy == "unknown":
            yield Diagnostic(
                "UNKNOWN_EXPANSION",
                "Expansion strategy is unknown.",
                ("instance_binding",),
                node_id=node.id,
                location=node.location,
            )
    for edge in graph.edges:
        if edge.binding == "unknown":
            yield Diagnostic(
                "UNKNOWN_INSTANCE_BINDING",
                f"Unknown {edge.kind} binding from {edge.source}.",
                ("instance_binding",),
                node_id=edge.target,
                location=edge.location,
            )


def _summarize(
    graph: WorkflowGraph, diagnostics: tuple[Diagnostic, ...]
) -> AnalysisResult:
    items = (*diagnostics, *_uncertainty(graph))
    affected = {dim for item in items for dim in item.affects}
    if "structure" in affected:
        affected.update(DIMENSIONS)
    if "dependencies" in affected:
        affected.add("instance_binding")
    total = 0
    unknown = 0
    for node in graph.nodes:
        width = node.expansion.cardinality
        if width is None or node.repetitions is None:
            unknown += 1
        elif node.kind == "task" and node.reachability == "unconditional":
            total += width * node.repetitions
    if total > MAX_INTEGER:
        affected.add("cardinality")
        items += (
            Diagnostic(
                "TOTAL_OUT_OF_RANGE",
                "Invocation total exceeds JSON safe integer range.",
                ("cardinality",),
            ),
        )
    summary = Summary(
        resolved_task_definitions=sum(d.kind == "task" for d in graph.definitions),
        logical_nodes=len(graph.nodes),
        edge_count=len(graph.edges),
        planned_task_invocations=None if "cardinality" in affected else total,
        unknown_cardinality_nodes=unknown,
    )
    return AnalysisResult(
        "partial" if affected else "complete",
        graph,
        summary,
        MappingProxyType(
            {dim: "partial" if dim in affected else "complete" for dim in DIMENSIONS}
        ),
        _ordered(items),
    )


def analyze_graph(
    graph: WorkflowGraph | None,
    *,
    diagnostics: tuple[Diagnostic, ...] = (),
    limits: AnalysisLimits = AnalysisLimits(),
) -> AnalysisResult:
    """Validate adapter output. Only a usable, bounded graph can yield a partial plan."""
    if graph is not None and (
        max(len(graph.definitions), len(graph.nodes)) > limits.max_graph_nodes
        or len(graph.edges) > limits.max_graph_edges
    ):
        return _error("ANALYSIS_LIMIT_EXCEEDED", "Graph exceeds analysis limits.")
    try:
        validate_diagnostics(
            diagnostics, {n.id for n in graph.nodes} if graph else set()
        )
        if any(d.severity == "error" for d in diagnostics):
            return _failure(diagnostics)
        if graph is None:
            return _error("INVALID_GRAPH", "Missing graph without an error diagnostic.")
        normalized = normalize(graph)
    except ValueError as exc:
        return _error("INVALID_GRAPH", str(exc))
    return _summarize(normalized, diagnostics)
