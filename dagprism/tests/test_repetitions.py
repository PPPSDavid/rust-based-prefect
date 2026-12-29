"""Repetition counts describe visits to a site, independently of map width."""

import json
from dataclasses import replace
from importlib.resources import files

import pytest
from dagprism.contracts.analysis import Source, to_report
from dagprism.core.analysis import analyze_graph
from dagprism.core.model import (
    MAX_INTEGER,
    Expansion,
    Location,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowNode,
)
from jsonschema import Draft202012Validator

SITE = WorkflowNode(
    "a",
    "work",
    "d",
    "task",
    "submitted",
    "unconditional",
    Expansion("map", 2),
    Location(2, 5),
)
BASE = WorkflowGraph("run", (WorkflowDefinition("d", "work", "task"),), (SITE,))
SOURCE = Source("python", "prefect")
SCHEMA = files("dagprism").joinpath("contracts", "analysis-0.1.schema.json")
VALIDATOR = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))


@pytest.mark.parametrize("visits,total", [(0, 0), (1, 2), (3, 6), (None, None)])
def test_repeated_map(visits, total):
    # P10
    result = analyze_graph(replace(BASE, nodes=(replace(SITE, repetitions=visits),)))
    assert result.summary and result.summary.logical_nodes == 1
    assert result.summary.planned_task_invocations == total
    assert result.summary.unknown_cardinality_nodes == int(visits is None)
    report = to_report(result, SOURCE)
    VALIDATOR.validate(report)
    node = report["graph"]["nodes"][0]
    assert node["expansion"] == {"strategy": "map", "cardinality": 2}
    if visits == 1:
        assert "repetitions" not in node
    else:
        assert node["repetitions"] == visits
    if visits is None:
        (diagnostic,) = result.diagnostics
        assert diagnostic.code == "UNKNOWN_REPETITIONS"
        assert diagnostic.affects == ("cardinality",)
        assert diagnostic.node_id == SITE.id and diagnostic.location == SITE.location
    else:
        assert result.status == "complete"


def test_conditional_map_preserves_width_when_reached():
    # P08
    site = replace(SITE, reachability="conditional", expansion=Expansion("map", 500))
    result = analyze_graph(replace(BASE, nodes=(site,)))
    assert result.summary and result.summary.planned_task_invocations is None
    assert result.summary.unknown_cardinality_nodes == 0
    node = to_report(result, SOURCE)["graph"]["nodes"][0]
    assert "repetitions" not in node
    assert node["expansion"]["cardinality"] == 500


def test_unknown_width_and_visits_count_once():
    site = replace(SITE, repetitions=None, expansion=Expansion("map", None))
    result = analyze_graph(replace(BASE, nodes=(site,)))
    assert result.summary and result.summary.unknown_cardinality_nodes == 1


def test_repeated_single_preserves_direct_binding():
    first = replace(SITE, repetitions=3, expansion=Expansion("single", 1))
    second = replace(first, id="b")
    edge = WorkflowEdge("a", "b", "data", "direct")
    result = analyze_graph(replace(BASE, nodes=(first, second), edges=(edge,)))
    assert result.status == "complete"
    assert result.summary and result.summary.planned_task_invocations == 6


def test_product_exceeds_safe_integer_range():
    result = analyze_graph(
        replace(BASE, nodes=(replace(SITE, repetitions=MAX_INTEGER),))
    )
    assert result.status == "partial"
    assert result.summary and result.summary.planned_task_invocations is None
    assert [d.code for d in result.diagnostics] == ["TOTAL_OUT_OF_RANGE"]


@pytest.mark.parametrize("value", [True, -1, MAX_INTEGER + 1, 1.5, "2"])
def test_invalid_repetitions(value):
    result = analyze_graph(replace(BASE, nodes=(replace(SITE, repetitions=value),)))
    assert result.status == "error"
    report = to_report(analyze_graph(BASE), SOURCE)
    report["graph"]["nodes"][0]["repetitions"] = value
    assert not VALIDATOR.is_valid(report)
