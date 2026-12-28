"""Cross-file coordinates in the static analysis contract."""

import json
from dataclasses import replace
from importlib.resources import files

import pytest
from dagprism.contracts.analysis import Source, to_report
from dagprism.core.analysis import analyze_graph
from dagprism.core.model import (
    AnalysisLimits,
    Diagnostic,
    Expansion,
    Location,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowNode,
)
from jsonschema import Draft202012Validator


def test_file_aware_locations_and_ordering():
    plain = Location(1, 1)
    first = Location(9, 2, "pkg/a.py")
    second = Location(1, 1, "pkg/b.py")
    node = WorkflowNode(
        "a",
        "task",
        "d",
        "task",
        "submitted",
        "unconditional",
        Expansion("single", 1),
        plain,
    )
    edge = WorkflowEdge("a", "b", "data", "direct", second)
    graph = WorkflowGraph(
        "flow",
        (WorkflowDefinition("d", "task", "task", second),),
        (node, replace(node, id="b", location=first)),
        (edge, replace(edge, location=first)),
    )
    diagnostics = tuple(
        Diagnostic("DYNAMIC", "Dynamic reference", ("identity",), location=loc)
        for loc in (second, first, plain, first)
    )
    report = to_report(
        analyze_graph(graph, diagnostics=diagnostics), Source("python", "prefect")
    )
    schema = files("dagprism").joinpath("contracts", "analysis-0.1.schema.json")
    validator = Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))
    validator.validate(report)
    locations = [d["location"] for d in report["diagnostics"]]
    assert locations == [
        {"line": 1, "column": 1},
        {"line": 9, "column": 2, "file": "pkg/a.py"},
        {"line": 1, "column": 1, "file": "pkg/b.py"},
    ]
    assert report["graph"]["definitions"][0]["location"] == locations[2]
    assert report["graph"]["nodes"][1]["location"] == locations[1]
    assert [e["location"] for e in report["graph"]["edges"]] == [locations[1]]
    locations[0]["file"] = None
    assert not validator.is_valid(report)


def test_blank_filename_is_invalid():
    definition = WorkflowDefinition("d", "task", "task", Location(1, 1, " "))
    result = analyze_graph(WorkflowGraph("flow", (definition,)))
    assert result.diagnostics[0].code == "INVALID_GRAPH"


@pytest.mark.parametrize(
    "field", ["max_modules", "max_import_depth", "max_total_source_bytes"]
)
def test_project_limits_use_nonnegative_safe_integers(field):
    assert replace(AnalysisLimits(), **{field: 0})
    for value in (-1, True, 2**53):
        with pytest.raises(ValueError):
            replace(AnalysisLimits(), **{field: value})
