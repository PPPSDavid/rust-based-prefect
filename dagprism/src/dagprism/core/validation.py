"""Check cross-record invariants before counting or projecting a workflow."""

from dataclasses import replace
from graphlib import CycleError, TopologicalSorter
from typing import get_args

from .model import (
    DIMENSIONS,
    MAX_INTEGER,
    Binding,
    DefinitionKind,
    Diagnostic,
    Invocation,
    Location,
    Reachability,
    Relationship,
    Strategy,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowNode,
)


def _check(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def _text(value: str) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _integer(value: int, minimum: int = 0) -> bool:
    return type(value) is int and minimum <= value <= MAX_INTEGER


def _location(loc: Location | None) -> None:
    if loc is not None:
        _check(loc.file is None or _text(loc.file), "Invalid source file")
        _check(
            _integer(loc.line, 1) and _integer(loc.column, 1),
            "Invalid source coordinates",
        )


def validate_diagnostics(items: tuple[Diagnostic, ...], nodes: set[str]) -> None:
    for item in items:
        _check(
            _text(item.code) and _text(item.message),
            "Missing diagnostic code or message",
        )
        _check(item.severity in ("warning", "error"), "Invalid severity")
        _check(
            item.node_id is None or (_text(item.node_id) and item.node_id in nodes),
            "Unknown diagnostic node",
        )
        _check(
            bool(item.affects)
            and set(item.affects) <= set(DIMENSIONS)
            and len(set(item.affects)) == len(item.affects),
            "Invalid diagnostic dimensions",
        )
        _location(item.location)


def _validate_node(node: WorkflowNode, definitions: dict[str, str]) -> None:
    _check(_text(node.id) and _text(node.name), "Missing node ID or name")
    _check(node.kind in (*get_args(DefinitionKind), "unknown"), "Invalid node kind")
    if node.definition_id is not None:
        _check(
            definitions.get(node.definition_id) == node.kind,
            "Unknown or mismatched definition",
        )
    _check(node.invocation in get_args(Invocation), "Invalid invocation")
    _check(node.reachability in get_args(Reachability), "Invalid reachability")
    _check(
        node.repetitions is None or _integer(node.repetitions),
        "Invalid repetition count",
    )
    strategy, count = node.expansion.strategy, node.expansion.cardinality
    _check(strategy in get_args(Strategy), "Invalid expansion strategy")
    _check(count is None or _integer(count), "Invalid expansion size")
    _check(
        strategy != "single" or count == 1, "Single invocation requires cardinality 1"
    )
    _location(node.location)


def _binding(edge: WorkflowEdge, left: int | None, right: int | None) -> None:
    """Known sizes must agree with the adapter's declared correspondence."""
    if edge.binding in ("direct", "broadcast"):
        _check(left in (None, 1), "Expected one source instance")
    if edge.binding in ("direct", "collect"):
        _check(right in (None, 1), "Expected one target instance")
    if edge.binding == "pairwise" and left is not None and right is not None:
        _check(left == right, "Pairwise binding requires equal sizes")


def normalize(graph: WorkflowGraph) -> WorkflowGraph:
    """Preserve adapter traversal order. Deduplicate relationships, not endpoint pairs."""
    _check(_text(graph.name), "Missing workflow name")
    definitions: dict[str, str] = {}
    for d in graph.definitions:
        _check(
            _text(d.id) and _text(d.name) and d.id not in definitions,
            "Invalid or duplicate definition",
        )
        _check(d.kind in get_args(DefinitionKind), "Invalid definition kind")
        _location(d.location)
        definitions[d.id] = d.kind
    order = {node.id: i for i, node in enumerate(graph.nodes)}
    _check(len(order) == len(graph.nodes), "Duplicate node ID")
    for node in graph.nodes:
        _validate_node(node, definitions)

    unique: dict[tuple[str, str, str], WorkflowEdge] = {}
    precedence: TopologicalSorter[str] = TopologicalSorter()
    for edge in graph.edges:
        _check(edge.source in order and edge.target in order, "Unknown edge endpoint")
        _check(
            edge.kind in get_args(Relationship) and edge.binding in get_args(Binding),
            "Invalid relationship",
        )
        _check(
            edge.source != edge.target,
            "Self-edges cannot represent loop-carried dependencies",
        )
        _binding(
            edge,
            graph.nodes[order[edge.source]].expansion.cardinality,
            graph.nodes[order[edge.target]].expansion.cardinality,
        )
        _location(edge.location)
        key = edge.source, edge.target, edge.kind
        existing = unique.setdefault(key, edge)
        _check(existing.binding == edge.binding, "Conflicting instance bindings")
        if edge.location is not None and (
            existing.location is None or edge.location < existing.location
        ):
            unique[key] = edge
        if edge.kind == "precedence":
            precedence.add(edge.target, edge.source)
    try:
        precedence.prepare()
    except CycleError as exc:
        raise ValueError("Cycle in execution precedence") from exc
    edges = sorted(
        unique.values(), key=lambda e: (order[e.source], order[e.target], e.kind)
    )
    return replace(graph, edges=tuple(edges))
