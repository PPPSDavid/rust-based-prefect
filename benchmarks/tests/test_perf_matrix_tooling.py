from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmarks.perf_matrix import (
    canonical_matrix_compare_key,
    compare_runs,
    load_matrix_run_json,
    parse_recipe_list,
    parse_thresholds,
)


def _payload(recipe: str, flow_p95: float, throughput: float, wall_p95: float) -> dict:
    return {
        "aggregates": [
            {
                "recipe": recipe,
                "repetitions": 3,
                "params": {},
                "wall_clock_seconds": {
                    "median": wall_p95 * 0.9,
                    "p95": wall_p95,
                    "p99": wall_p95 * 1.1,
                },
                "throughput": {
                    "transitions_per_sec": {
                        "median": throughput,
                        "p95": throughput * 0.95,
                        "p99": throughput * 0.9,
                    }
                },
                "latency_ms": {
                    "create_flow": {
                        "p50": flow_p95 * 0.7,
                        "p95": flow_p95,
                        "p99": flow_p95 * 1.2,
                    },
                    "set_flow_state": {"p50": 1.0, "p95": 2.0, "p99": 3.0},
                },
                "process": {"cpu_seconds_used": {"median": 1.0, "p95": 1.2}},
                "sqlite": {"db_bytes_growth": {"median": 100.0, "p95": 120.0}},
                "notes": [],
            }
        ]
    }


def test_parse_recipe_list() -> None:
    assert parse_recipe_list("a,b, c ,,") == ["a", "b", "c"]


def test_parse_thresholds() -> None:
    parsed = parse_thresholds(
        "latency_ms.create_flow.p95=0.10,throughput.transitions_per_sec.median=0.15"
    )
    assert parsed["latency_ms.create_flow.p95"] == 0.10
    assert parsed["throughput.transitions_per_sec.median"] == 0.15


def test_compare_detects_regression() -> None:
    baseline = _payload("r1", flow_p95=10.0, throughput=100.0, wall_p95=5.0)
    candidate = _payload("r1", flow_p95=12.0, throughput=92.0, wall_p95=5.2)
    result = compare_runs(
        baseline,
        candidate,
        {
            "latency_ms.create_flow.p95": 0.10,
            "throughput.transitions_per_sec.median": 0.05,
            "wall_clock_seconds.p95": 0.10,
        },
    )
    assert result.get("compatible") is True
    assert result.get("compare_skipped") is False
    assert result["pass"] is False
    metrics = {row["metric"] for row in result["regressions"]}
    assert "latency_ms.create_flow.p95" in metrics
    assert "throughput.transitions_per_sec.median" in metrics
    assert "wall_clock_seconds.p95" not in metrics


def test_compare_skips_incompatible_benchmark_mode() -> None:
    baseline = {
        "metadata": {"matrix_compare_key": "preset:lite"},
        "recipes": ["small_narrow_few_write_cold", "medium_narrow_heavy_mixed_warm"],
        "aggregates": [],
    }
    candidate = {
        "metadata": {"matrix_compare_key": "preset:full"},
        "recipes": [],
        "aggregates": [],
    }
    result = compare_runs(baseline, candidate, {})
    assert result["compare_skipped"] is True
    assert result["compatible"] is False
    assert result["comparisons"] == []
    assert "Benchmark mode mismatch" in result["reason"]
    assert "preset:lite" in result["reason"]


def test_canonical_key_matches_preset_when_recipes_align() -> None:
    assert (
        canonical_matrix_compare_key(
            ["medium_narrow_heavy_mixed_warm", "small_narrow_few_write_cold"]
        )
        == "preset:lite"
    )


def test_concurrency_preset_recipes_exist() -> None:
    from benchmarks.perf_matrix import _presets, _recipe_catalog

    catalog = _recipe_catalog()
    for name in _presets()["concurrency"]:
        assert name in catalog
        recipe = catalog[name]
        assert recipe.fsm_task_lifecycle or recipe.mixed_reader_count > 1


def test_canonical_key_matches_concurrency_preset() -> None:
    from benchmarks.perf_matrix import _presets

    recipes = _presets()["concurrency"]
    assert canonical_matrix_compare_key(recipes) == "preset:concurrency"


def test_load_matrix_run_json_rejects_array(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"engine": "x"}]), encoding="utf-8")
    with pytest.raises(ValueError, match="JSON array"):
        load_matrix_run_json(bad)


@pytest.mark.parametrize(
    "field",
    [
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
    ],
)
def test_incompatible_metadata(field: str) -> None:
    base = _payload("r1", 1, 1, 1)
    cand = _payload("r1", 1, 1, 1)
    base["metadata"] = {field: "old"}
    for metadata in ({field: "new"}, {}):
        cand["metadata"] = metadata
        result = compare_runs(base, cand, {"wall_clock_seconds.p95": 0.1})
        assert result["compare_skipped"] and field in result["reason"]
        assert not result["comparisons"]


@pytest.mark.parametrize("bad", [None, "1", True, float("nan"), float("inf"), -1, 0])
def test_invalid_timing_is_never_an_improvement(bad: object) -> None:
    base = _payload("r1", 1, 1, 1)
    cand = _payload("r1", 1, 1, 1)
    cand["aggregates"][0]["wall_clock_seconds"]["p95"] = bad
    metric = "wall_clock_seconds.p95"
    for left, right in ((base, cand), (cand, base)):
        result = compare_runs(left, right, {metric: 0.1})
        assert result["compare_skipped"] and metric in result["reason"]


def test_missing_metric_and_empty_thresholds_cannot_pass() -> None:
    base = _payload("r1", 1, 1, 1)
    cand = _payload("r1", 1, 1, 1)
    del cand["aggregates"][0]["latency_ms"]["create_flow"]
    for thresholds in ({}, {"latency_ms.create_flow.p95": 0.1}, {"typo": 0.1}):
        assert compare_runs(base, cand, thresholds)["compare_skipped"]


def test_mixed_workload_compares_only_applicable_defaults() -> None:
    base = _payload("r1", 1, 1, 1)
    micro = _payload("micro", 1, 0, 1)["aggregates"][0]
    micro.update(params={"decorator_map_width": 10}, latency_ms={})
    base["aggregates"].append(micro)
    result = compare_runs(
        base,
        base,
        {
            "latency_ms.create_flow.p95": 0.1,
            "latency_ms.set_flow_state.p95": 0.1,
            "throughput.transitions_per_sec.median": 0.1,
            "wall_clock_seconds.p95": 0.1,
        },
    )
    assert result["pass"]
    assert len(result["comparisons"]) == 5


def test_repetition_mismatch_is_not_comparable():
    a = _payload("r1", 1, 2, 3)
    b = _payload("r1", 1, 2, 3)
    b["aggregates"][0]["repetitions"] = 1
    assert compare_runs(a, b, {"wall_clock_seconds.p95": 0.1})["compare_skipped"]
