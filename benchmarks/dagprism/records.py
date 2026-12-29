"""Reduce observed runs to deterministic site counts and logical edges."""

from typing import Any


def normalize(runs: list[Any], keys: dict[str, str]) -> dict[str, Any]:
    by_id = {run.id: run.name for run in runs}
    if len(by_id) != len(runs):
        raise ValueError("Duplicate task run")
    sites: dict[str, list[Any]] = {}
    links: dict[tuple[str, str, str], set[tuple[Any, Any]]] = {}
    for run in runs:
        definition = keys.get(run.task_key)
        if not definition or not run.name:
            raise ValueError("Unrecognized task run")
        row = sites.setdefault(run.name, [definition, 0])
        if row[0] != definition:
            raise ValueError("Ambiguous site label")
        row[1] += 1
        for arg, inputs in run.task_inputs.items():
            for item in inputs:
                if item.input_type != "task_run":
                    continue
                if item.id not in by_id:
                    raise ValueError("Unmatched upstream task run")
                kind = "precedence" if arg == "wait_for" else "data"
                edge = (by_id[item.id], run.name, kind)
                links.setdefault(edge, set()).add((item.id, run.id))
    edges = sorted(links)
    coverage = []
    for edge in edges:
        pairs = links[edge]
        coverage.append(
            [len({a for a, _ in pairs}), len({b for _, b in pairs}), len(pairs)]
        )
    return {"sites": sites, "edges": [list(e) for e in edges], "coverage": coverage}
