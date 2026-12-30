"""Offline checks for the Prefect validation corpus and its scoring rules."""

import copy
import json
from types import SimpleNamespace

import pytest

from benchmarks.dagprism.records import normalize
from benchmarks.dagprism.validation import (
    BASELINE,
    compare,
    replay,
    static_plan,
    upstream,
)


def test_upstream_manifest():
    rows = upstream()
    assert len(rows) >= 5
    assert all(row["match"] for row in rows)
    assert any(row["status"] == "complete" for row in rows)


def test_replay_pinned_prefect_records():
    result = replay(json.loads(BASELINE.read_text()))
    assert result["passed"]
    assert result["false_complete"] == 0
    assert result["complete"] >= 8
    assert result["partial"] >= 3
    assert result["complete"] + result["partial"] == len(result["rows"])


def test_compares_sites_and_edge_kinds_without_using_order():
    plan = static_plan("chain")
    observed = {
        "sites": {"second": ["step", 1], "first": ["step", 1]},
        "edges": [["first", "second", "data"], ["first", "second", "precedence"]],
        "coverage": [[1, 1, 1], [1, 1, 1]],
    }
    assert compare(plan, observed) == []
    observed["edges"].pop()
    assert compare(plan, observed) == ["dependencies"]
    observed["sites"]["first"][0] = "other"
    assert "definitions" in compare(plan, observed)


def test_equal_totals_do_not_mask_wrong_sites():
    observed = {
        "sites": {"first": ["step", 2], "second": ["step", 0]},
        "edges": [],
        "coverage": [],
    }
    assert "cardinality" in compare(static_plan("chain"), observed)


def test_regression_cannot_pass_by_abstaining_or_losing_rows():
    baseline = json.loads(BASELINE.read_text())
    bad = copy.deepcopy(baseline)
    bad["cases"]["chain"]["edges"] = []
    report = replay(bad)
    assert not report["passed"] and report["false_complete"] == 1
    bad["cases"].pop("chain")
    with pytest.raises(ValueError):
        replay(bad)
    baseline["source_sha256"] = "stale"
    with pytest.raises(ValueError):
        replay(baseline)


def test_partial_runs_are_not_counted_as_exact_matches():
    report = replay(json.loads(BASELINE.read_text()))
    rows = [r for r in report["rows"] if r["status"] == "partial"]
    assert all(row["mismatches"] is None and row["codes"] for row in rows)
    assert report["checked"]["cardinality"] == report["complete"]


def task(run_id, name, inputs):
    return SimpleNamespace(
        id=run_id, task_key="step-key", name=name, task_inputs=inputs
    )


def test_prefect_inputs_are_joined_by_run_id_and_deduplicated():
    parent = SimpleNamespace(input_type="task_run", id="a")
    runs = [
        task("b", "second", {"x": [parent, parent], "wait_for": [parent]}),
        task("a", "first", {}),
    ]
    observed = normalize(runs, {"step-key": "step"})
    assert observed["edges"] == [
        ["first", "second", "data"],
        ["first", "second", "precedence"],
    ]
    with pytest.raises(ValueError):
        normalize(runs[:1], {"step-key": "step"})
    with pytest.raises(ValueError):
        normalize(runs, {})


def test_empty_map_does_not_require_a_phantom_task_run():
    assert (
        compare(
            static_plan("empty"),
            {"sites": {"single": ["step", 1]}, "edges": [], "coverage": []},
        )
        == []
    )


def test_offline_entrypoint_never_loads_workflows():
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    command = """import sys
sys.path[:0]=sys.argv[1:]
from benchmarks.dagprism.__main__ import matrix
assert matrix(None)["passed"]
assert not {"prefect","benchmarks.dagprism.flows","prefect_compat","ironflow_engine"} & sys.modules.keys()
"""
    subprocess.run(
        [sys.executable, "-IS", "-c", command, str(root), str(root / "dagprism/src")],
        check=True,
        timeout=30,
    )


def test_mapped_edges_must_cover_every_pair_and_collect_all():
    observed = {
        "sites": {"start": ["step", 3], "finish": ["other", 3], "collect": ["step", 1]},
        "edges": [["finish", "collect", "data"], ["start", "finish", "data"]],
        "coverage": [[3, 1, 3], [1, 1, 1]],
    }
    plan = static_plan("mapped")
    assert compare(plan, observed) == ["dependencies"]
    observed["coverage"][1] = [3, 3, 9]
    assert compare(plan, observed) == ["dependencies"]
    observed["coverage"][1] = [3, 3, 3]
    assert compare(plan, observed) == []


def test_backlog_and_real_project_controls():
    repeated = static_plan("same_definition")
    assert repeated["total"] == 6 and len(repeated["sites"]) == 4
    assert {row[0] for row in repeated["sites"].values()} == {"step"}
    accumulation = static_plan("accumulation")
    assert accumulation["status"] == "complete" and accumulation["total"] == 4
    assert accumulation["coverage"] == [[3, 1, 3]]
    cases = json.loads(BASELINE.read_text())["cases"]
    assert cases["accumulation"]["edges"] == [["page", "table", "data"]]
    assert cases["accumulation"]["coverage"] == [[3, 1, 3]]


def test_abstaining_cannot_hide_a_regression(monkeypatch):
    from benchmarks.dagprism import validation

    def analyze(flow):
        plan = static_plan(flow)
        if flow == "chain":
            plan.update(status="partial", codes=["UNKNOWN_CARDINALITY"])
        return plan

    monkeypatch.setattr(validation, "static_plan", analyze)
    result = replay(json.loads(BASELINE.read_text()))
    assert not result["passed"] and result["false_complete"] == 0


def test_live_evidence_drift_fails_even_on_partial_probes():
    from benchmarks.dagprism.__main__ import matrix

    snapshot = json.loads(BASELINE.read_text())
    snapshot["cases"]["carried"]["edges"] = []
    result = matrix(snapshot)
    assert not result["matches_snapshot"] and not result["passed"]
