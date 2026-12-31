"""Check benchmark semantics without live Prefect or tokenizer dependencies."""

import json

import pytest

from benchmarks.dagprism import context, performance


def test_scale_shapes():
    cases = {c.name: c for c in performance.workloads()}
    assert len(cases) == 12
    for name in ("linear-10", "wide-10", "modules-10", "map-100000", "map-1000000"):
        case = cases[name]
        report = case.analyze()
        assert report["status"] == "complete"
        assert performance.check(case, report)
    assert len(cases["modules-100"].sources) == 100
    report["summary"]["logical_nodes"] = 1000000
    assert not performance.check(case, report)


def test_aa_uses_two_distinct_sample_sets():
    metrics = performance.statistics([1, 2, 3], [1, 3, 8])
    assert metrics["median_ms"] == 2
    assert metrics["repeat_median_ms"] == 3
    assert metrics["change_pct"] == 50
    assert metrics["p95_ms"] == pytest.approx(2.9)
    assert metrics["samples_ms"] == [[1, 2, 3], [1, 3, 8]]


def test_focus_preserves_decorators_and_resolves_transitive_cycles():
    source = """from prefect import flow,task
@task
def t(): pass
def unrelated(): raise Exception()
def helper(): return helper(), t()
@flow
def main(): helper()
"""
    assert (
        context.focused(source, "main")
        == source.replace("def unrelated(): raise Exception()\n", "").rstrip()
    )


def test_tokens_group_by_corpus_and_charge_unknown_fallback():
    rows = [
        {"group": "probe", "total": 0, "tokens": {"focused": 12, "text": 3}},
        {"group": "probe", "total": None, "tokens": {"focused": 9, "text": 4}},
        {"group": "upstream", "total": 2, "tokens": {"focused": 7, "text": 5}},
    ]
    assert context.aggregate(rows)["probe"] == {
        "tokens": {"focused": 21, "text": 7},
        "unknown_focused_tokens": 9,
    }


def test_smoke(tmp_path, monkeypatch):
    monkeypatch.setattr(
        performance,
        "workloads",
        lambda: [
            performance.Workload(
                "map-2",
                {"main.py": performance.PREFIX + "    step.map(range(2))\n"},
                1,
                0,
                2,
            )
        ],
    )
    out = tmp_path / "sample"
    assert performance.main(["--out", str(out), "--repetitions", "1"]) == 0
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["quality"]["probes"]["passed"]
    assert report["token_context"] is None
    (row,) = report["scales"]
    assert row["sdk_peak_bytes"] > 0
    assert row["cli"]["median_ms"] > 0
    assert "map-2" in out.with_suffix(".md").read_text()
    with pytest.raises(SystemExit):
        performance.main(["--out", str(out), "--repetitions", "0"])


def test_optional_query_payloads(monkeypatch, tmp_path):
    import dagprism

    path = tmp_path / "main.py"
    path.write_text(performance.PREFIX + "    step.submit(42)\n")
    monkeypatch.delattr(dagprism, "project_report", raising=False)
    baseline = context.payloads(path, "run")
    assert baseline.keys() == {"source", "focused", "text", "full_json"}
    monkeypatch.setattr(
        dagprism,
        "project_report",
        lambda report, view: {"view": view, "status": report["status"]},
        raising=False,
    )
    projected = context.payloads(path, "run")
    assert baseline.items() <= projected.items()
    for key in ("summary", "graph"):
        assert json.loads(projected[key]) == {"view": key, "status": "complete"}
