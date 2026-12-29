"""Static report 0.1, independent of the runtime manifest and internal field layout."""

import json
import math
from dataclasses import dataclass
from typing import Any

from ..core.analysis import AnalysisResult
from ..core.model import MAX_INTEGER, Location, WorkflowGraph


@dataclass(frozen=True, slots=True)
class Source:
    language: str
    framework: str
    filename: str | None = None
    entrypoint: str | None = None

    def __post_init__(self) -> None:
        for value in (
            self.language,
            self.framework,
            *(v for v in (self.filename, self.entrypoint) if v is not None),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Expected nonblank source metadata")


def location_dict(loc: Location) -> dict[str, int | str]:
    coordinates: dict[str, int | str] = {"line": loc.line, "column": loc.column}
    if loc.file is not None:
        coordinates["file"] = loc.file
    return coordinates


def _location(loc: Location | None) -> dict[str, int | str] | None:
    return location_dict(loc) if loc else None


def _copy_json(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int) and abs(value) <= MAX_INTEGER:
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, list):
        return [_copy_json(x) for x in value]
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return {k: _copy_json(v) for k, v in value.items()}
    raise ValueError("Expected JSON metadata with safe integers and finite numbers")


def _graph(graph: WorkflowGraph, extensions: dict[str, Any]) -> dict[str, Any]:
    if extensions.keys() - {n.id for n in graph.nodes}:
        raise ValueError("Unknown node for extension")
    nodes = []
    for n in graph.nodes:
        item: dict[str, Any] = {
            "id": n.id,
            "definition_id": n.definition_id,
            "name": n.name,
            "kind": n.kind,
            "invocation": n.invocation,
            "reachability": n.reachability,
            "expansion": {
                "strategy": n.expansion.strategy,
                "cardinality": n.expansion.cardinality,
            },
            "location": _location(n.location),
        }
        if n.repetitions != 1:
            item["repetitions"] = n.repetitions
        if n.id in extensions:
            namespaces = extensions[n.id]
            if not isinstance(namespaces, dict) or not all(
                isinstance(k, str) and k.strip() and isinstance(v, dict)
                for k, v in namespaces.items()
            ):
                raise ValueError("Expected a namespace to object mapping")
            item["extensions"] = _copy_json(namespaces)
        nodes.append(item)
    return {
        "name": graph.name,
        "definitions": [
            {
                "id": d.id,
                "name": d.name,
                "kind": d.kind,
                "location": _location(d.location),
            }
            for d in graph.definitions
        ],
        "nodes": nodes,
        "edges": [
            {
                "from": e.source,
                "to": e.target,
                "kind": e.kind,
                "binding": e.binding,
                "location": _location(e.location),
            }
            for e in graph.edges
        ],
    }


def to_report(
    result: AnalysisResult, source: Source, *, extensions: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Only presentation metadata belongs in extensions, keyed by node then namespace."""
    summary = result.summary
    return {
        "schema_version": "0.1",
        "status": result.status,
        "source": {
            "language": source.language,
            "framework": source.framework,
            "filename": source.filename,
            "entrypoint": source.entrypoint,
        },
        "completeness": dict(result.completeness),
        "summary": {
            "resolved_task_definitions": summary.resolved_task_definitions,
            "logical_nodes": summary.logical_nodes,
            "edge_count": summary.edge_count,
            "planned_task_invocations": summary.planned_task_invocations,
            "unknown_cardinality_nodes": summary.unknown_cardinality_nodes,
        }
        if summary
        else None,
        "graph": _graph(result.graph, extensions or {}) if result.graph else None,
        "diagnostics": [
            {
                "code": d.code,
                "severity": d.severity,
                "message": d.message,
                "node_id": d.node_id,
                "location": _location(d.location),
                "affects": list(d.affects),
            }
            for d in result.diagnostics
        ],
    }


def dumps(report: dict[str, Any]) -> str:
    return json.dumps(
        report,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
