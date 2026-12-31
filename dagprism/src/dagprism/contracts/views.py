"""Question-specific JSON projections of a public analysis report."""

from copy import deepcopy
from typing import Any

VIEWS = ("summary", "graph", "dependencies", "diagnostics")
_NODE_FIELDS = (
    "id",
    "definition_id",
    "name",
    "kind",
    "invocation",
    "reachability",
    "repetitions",
    "strategy",
    "cardinality",
)
_EDGE_FIELDS = ("from", "to", "kind", "binding")


def validate_selector(view: str | None, node: str | None) -> None:
    if view == "dependencies":
        if not node or not node.strip():
            raise ValueError("dependencies requires --node ID")
    elif node is not None:
        raise ValueError("--node is only valid with --view dependencies")


def _topology(graph: dict[str, Any], node: str | None) -> dict[str, Any]:
    # Preserve report order and both relations when a pair has data and wait edges.
    neighbors = {node}
    edges = []
    for edge in graph["edges"]:
        if node is None or node in (edge["from"], edge["to"]):
            edges.append([edge[field] for field in _EDGE_FIELDS])
            neighbors.update((edge["from"], edge["to"]))
    nodes = []
    for site in graph["nodes"]:
        if node is not None and site["id"] not in neighbors:
            continue
        row = {"repetitions": 1, **site, **site["expansion"]}
        nodes.append([row[field] for field in _NODE_FIELDS])
    if node is not None and not nodes:
        raise ValueError("Unknown node ID. Select an ID from the graph view.")
    return {
        "node_fields": list(_NODE_FIELDS),
        "nodes": nodes,
        "edge_fields": list(_EDGE_FIELDS),
        "edges": edges,
    }


def project_report(
    report: dict[str, Any], view: str, *, node: str | None = None
) -> dict[str, Any]:
    """Select facts from an analyzer report without rerunning analysis.

    Counts, status, incomplete dimensions and diagnostic codes always refer to
    the whole flow. Dependencies include only direct edges touching one site.
    """
    if view not in VIEWS:
        raise ValueError(f"Expected one of {VIEWS}")
    validate_selector(view, node)
    summary = report["summary"]
    result: dict[str, Any] = {
        "view": view,
        "status": report["status"],
        "invocations": summary["planned_task_invocations"] if summary else None,
        "gaps": {
            key: state
            for key, state in report["completeness"].items()
            if state != "complete"
        },
        "codes": sorted({d["code"] for d in report["diagnostics"]}),
    }
    if view == "diagnostics":
        result["diagnostics"] = deepcopy(report["diagnostics"])
    if view in ("graph", "dependencies"):
        if node is not None:
            result["node"] = node
        if report["graph"] is not None:
            result.update(_topology(report["graph"], node))
        else:
            result.update(nodes=None, edges=None)
    return result
