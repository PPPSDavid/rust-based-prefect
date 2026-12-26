"""Validate comparable matrix inputs before calculating regression percentages."""

from __future__ import annotations

import math
from typing import Any

_FIELDS = (
    "python_version",
    "rust_version",
    "os",
    "architecture",
    "build_profile",
    "persistence_backend",
    "rust_fsm_active",
    "seed",
    "jobs",
    "warmups",
    "repetitions",
    "workload_config",
)
_MICRO_PROFILES = (
    "decorator_map_width",
    "reference_flow",
    "decorator_submit_width",
    "decorator_hook_profile",
    "gcl_profile",
    "subflow_profile",
    "resolve_terminal_children",
)


def _rows(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = {}
    aggregates = run.get("aggregates")
    if not isinstance(aggregates, list) or not aggregates:
        raise ValueError("Missing or empty aggregates.")
    for row in aggregates:
        name = row.get("recipe") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name or name in rows:
            raise ValueError(f"Invalid or duplicate recipe: {name!r}.")
        rows[name] = row
    recipes = run.get("recipes", list(rows))
    if (
        not isinstance(recipes, list)
        or not all(isinstance(r, str) for r in recipes)
        or sorted(rows) != sorted(recipes)
    ):
        raise ValueError("Missing or unexpected recipe aggregates.")
    return rows


def _metric(row: dict[str, Any], path: str) -> float:
    # Operation names (such as query.list_events) can themselves contain dots.
    group, _, suffix = path.partition(".")
    op, _, stat = suffix.rpartition(".")
    stats = row.get(group)
    if op and isinstance(stats, dict):
        stats = stats.get(op)
    value = stats.get(stat) if isinstance(stats, dict) else None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"{row['recipe']}: missing or invalid metric {path}.")
    return float(value)


def compare_metrics(
    baseline: dict[str, Any], candidate: dict[str, Any], thresholds: dict[str, float]
) -> list[dict[str, Any]]:
    left = baseline.get("metadata", {})
    right = candidate.get("metadata", {})
    if not isinstance(left, dict) or not isinstance(right, dict):
        raise ValueError("Invalid run metadata.")
    for field in _FIELDS:
        if field in left or field in right:
            if left.get(field) is None or left[field] != right.get(field):
                raise ValueError(f"Benchmark metadata mismatch: {field}.")
    for metric, limit in thresholds.items():
        if not math.isfinite(limit) or limit < 0:
            raise ValueError(f"Invalid threshold for {metric}.")

    base, cand = _rows(baseline), _rows(candidate)
    if base.keys() != cand.keys():
        raise ValueError("Recipe aggregates differ.")
    comparisons = []
    for recipe in sorted(base):
        a, b = base[recipe], cand[recipe]
        repetitions = a.get("repetitions")
        if repetitions != b.get("repetitions") or repetitions != left.get(
            "repetitions", repetitions
        ):
            raise ValueError(f"{recipe}: sample counts differ.")
        params = a.get("params", {})
        if not isinstance(params, dict) or params != b.get("params", {}):
            raise ValueError(f"{recipe}: workload parameters differ.")
        micro = any(params.get(key) is not None for key in _MICRO_PROFILES)
        for metric, limit in thresholds.items():
            # Microbenchmarks measure whole invocations, not individual flow operations.
            if micro and metric in (
                "latency_ms.create_flow.p95",
                "latency_ms.set_flow_state.p95",
            ):
                continue
            before, after = _metric(a, metric), _metric(b, metric)
            if (
                micro
                and metric == "throughput.transitions_per_sec.median"
                and before == after == 0
            ):
                continue
            if before == 0 or after == 0:
                raise ValueError(f"{recipe}: zero metric {metric}.")
            delta = (after - before) / before
            regression = -delta if metric.startswith("throughput.") else delta
            comparisons.append(
                {
                    "recipe": recipe,
                    "metric": metric,
                    "baseline": before,
                    "candidate": after,
                    "delta_pct": delta * 100,
                    "threshold_pct": limit * 100,
                    "regression": regression > limit,
                }
            )
    if not comparisons:
        raise ValueError("No applicable metrics to compare.")
    return comparisons
