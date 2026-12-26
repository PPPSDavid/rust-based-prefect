"""Check the packaged JSON contract independently of the Python validator."""

import json
from dataclasses import replace
from importlib.resources import files

import pytest
from jsonschema import Draft202012Validator
from static_planner.contracts.analysis import Source, dumps, to_report
from static_planner.core.analysis import analyze_graph
from static_planner.core.model import (
    DIMENSIONS,
    Diagnostic,
    Expansion,
    Location,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowNode,
)


@pytest.fixture(scope="module")
def validator():
    path = files("static_planner").joinpath("contracts", "analysis-0.1.schema.json")
    schema = json.loads(path.read_text(encoding="utf-8"))
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


SOURCE = Source("python", "prefect", entrypoint="run")
LOCATION = Location(1, 1)
A = WorkflowNode(
    "a",
    "clean",
    "d",
    "task",
    "submitted",
    "unconditional",
    Expansion("single", 1),
    LOCATION,
)


def _report(status):
    if status == "error":
        error = Diagnostic("SYNTAX_ERROR", "Invalid syntax", DIMENSIONS, "error")
        return to_report(analyze_graph(None, diagnostics=(error,)), SOURCE)
    size = None if status == "partial" else 0
    graph = WorkflowGraph(
        "run",
        (WorkflowDefinition("d", "clean", "task", LOCATION),),
        (A, replace(A, id="b", expansion=Expansion("map", size))),
        (WorkflowEdge("a", "b", "data", "broadcast"),),
    )
    return to_report(
        analyze_graph(graph), SOURCE, extensions={"b": {"prefect": {"tags": ["test"]}}}
    )


@pytest.mark.parametrize("status", ["complete", "partial", "error"])
def test_valid_reports(validator, status):
    report = _report(status)
    assert report["status"] == status
    validator.validate(json.loads(dumps(report)))


@pytest.mark.parametrize(
    "status,path,value",
    [
        ("complete", ("schema_version",), "0.2"),
        ("complete", ("status",), "success"),
        ("complete", ("source", "language"), ""),
        ("complete", ("completeness", "identity"), "partial"),
        ("complete", ("summary", "planned_task_invocations"), None),
        ("complete", ("summary", "edge_count"), -1),
        ("complete", ("summary", "logical_nodes"), 2**53),
        ("complete", ("graph", "definitions", 0, "kind"), "unknown"),
        ("complete", ("graph", "nodes", 0, "location", "line"), 0),
        ("complete", ("graph", "nodes", 0, "expansion", "cardinality"), 0),
        ("complete", ("graph", "nodes", 0, "expansion", "cardinality"), True),
        ("complete", ("graph", "nodes", 1, "extensions"), {"": {}}),
        ("complete", ("graph", "nodes", 1, "extensions"), {"prefect": []}),
        ("complete", ("graph", "nodes", 1, "extra"), {}),
        ("complete", ("graph", "edges", 0, "binding"), "map"),
        ("partial", ("completeness", "cardinality"), "complete"),
        ("partial", ("summary", "planned_task_invocations"), 2),
        ("partial", ("completeness", "dependencies"), "unknown"),
        ("partial", ("diagnostics",), []),
        ("partial", ("diagnostics", 0, "severity"), "error"),
        ("partial", ("diagnostics", 0, "affects"), []),
        ("partial", ("diagnostics", 0, "affects"), ["identity", "identity"]),
        ("partial", ("graph",), None),
        ("error", ("completeness", "structure"), "partial"),
        ("error", ("diagnostics", 0, "severity"), "warning"),
        ("error", ("graph",), _report("complete")["graph"]),
    ],
)
def test_invalid_reports(validator, status, path, value):
    report = _report(status)
    obj = report
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = value
    assert not validator.is_valid(report)


def test_nullable_fields_are_required(validator):
    report = _report("error")
    del report["graph"]
    assert not validator.is_valid(report)


def test_extension_is_only_a_detached_annotation():
    result = analyze_graph(WorkflowGraph("run", (), (replace(A, definition_id=None),)))
    plain = to_report(result, SOURCE)
    metadata = {"a": {"prefect": {"tags": ["test"]}}}
    annotated = to_report(result, SOURCE, extensions=metadata)
    metadata["a"]["prefect"]["tags"].clear()
    assert annotated["graph"]["nodes"][0].pop("extensions") == {
        "prefect": {"tags": ["test"]}
    }
    assert annotated == plain


@pytest.mark.parametrize(
    "invalid", [float("nan"), float("inf"), 2**53, {1: "integer key"}, {1, 2}]
)
def test_extensions_require_safe_json(invalid):
    result = analyze_graph(WorkflowGraph("run", (), (replace(A, definition_id=None),)))
    with pytest.raises(ValueError):
        to_report(result, SOURCE, extensions={"a": {"prefect": {"invalid": invalid}}})
