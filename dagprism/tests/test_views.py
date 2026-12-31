"""Projections preserve evidence, including counts that remain unknown."""

import json

import pytest

from dagprism import analyze_flow_source, project_report

SOURCE = """from prefect import flow, task
@task(name="same")
def first(x): return x
@task(name="same")
def other(x): return x
@flow
def pipeline(items):
    a = first.submit(1)
    b = first.submit(a, wait_for=[a])
    c = other.submit(b)
    return first.submit(c)
"""


def test_summary_distinguishes_zero_unknown_and_partial_with_known_total():
    empty = analyze_flow_source("from prefect import flow\n@flow\ndef f(): pass")
    assert project_report(empty, "summary") == {
        "view": "summary",
        "status": "complete",
        "invocations": 0,
        "gaps": {},
        "codes": [],
    }
    partial = analyze_flow_source(
        SOURCE.split("    b =")[0] + "    for i in range(3): a = first.submit(a)"
    )
    result = project_report(partial, "summary")
    assert result["status"] == "partial" and result["invocations"] == 4
    assert result["gaps"] == {"dependencies": "partial", "instance_binding": "partial"}
    assert "LOOP_CARRIED_DEPENDENCY" in result["codes"]
    mapped = analyze_flow_source(SOURCE.replace("first.submit(1)", "first.map(items)"))
    summary = project_report(mapped, "summary")
    assert summary["invocations"] is None and "cardinality" in summary["gaps"]
    assert "UNKNOWN_CARDINALITY" in summary["codes"]
    assert "graph" not in summary and "source" not in summary


def test_compact_graph_separates_definition_and_site_and_retains_typed_edges():
    report = analyze_flow_source(SOURCE)
    before = json.dumps(report)
    graph = project_report(report, "graph")
    nodes = graph["nodes"]
    assert [n[0] for n in nodes] == ["n1", "n2", "n3", "n4"]
    assert nodes[0][1] == nodes[1][1] != nodes[2][1]
    assert {n[2] for n in nodes} == {"same"}
    assert graph["edges"] == [
        [e[key] for key in graph["edge_fields"]] for e in report["graph"]["edges"]
    ]
    assert {e[2] for e in graph["edges"]} == {"data", "precedence"}
    assert project_report(report, "graph") == graph
    assert json.dumps(report) == before


def test_expansion_and_reachability_are_not_collapsed_to_totals():
    source = SOURCE.split("    a =")[0] + "    for i in range(3): first.map([1,2])"
    graph = project_report(analyze_flow_source(source), "graph")
    node = dict(zip(graph["node_fields"], graph["nodes"][0], strict=True))
    assert (node["repetitions"], node["strategy"], node["cardinality"]) == (3, "map", 2)
    assert graph["invocations"] == 6
    conditional = analyze_flow_source(
        SOURCE.split("    a =")[0] + "    if items: first.map(items)"
    )
    graph = project_report(conditional, "graph")
    node = dict(zip(graph["node_fields"], graph["nodes"][0], strict=True))
    assert node["reachability"] == "conditional" and node["cardinality"] is None
    diagnostics = project_report(conditional, "diagnostics")
    assert diagnostics["diagnostics"] == conditional["diagnostics"]
    assert diagnostics["gaps"] == graph["gaps"]


def test_dependencies_query_both_directions_one_hop_only():
    report = analyze_flow_source(SOURCE)
    view = project_report(report, "dependencies", node="n2")
    assert view["node"] == "n2"
    assert view["invocations"] == 4
    assert [n[0] for n in view["nodes"]] == ["n1", "n2", "n3"]
    assert len(view["edges"]) == 3
    assert all("n2" in edge[:2] for edge in view["edges"])
    single = analyze_flow_source(SOURCE.split("    b =")[0])
    isolated = project_report(single, "dependencies", node="n1")
    assert len(isolated["nodes"]) == 1 and isolated["edges"] == []


@pytest.mark.parametrize(
    "view,node",
    [
        ("dependencies", None),
        ("dependencies", "same"),
        ("graph", "n1"),
        ("other", None),
    ],
)
def test_invalid_query_is_explicit(view, node):
    with pytest.raises(ValueError):
        project_report(analyze_flow_source(SOURCE), view, node=node)


@pytest.mark.parametrize("view", ["summary", "graph", "dependencies", "diagnostics"])
def test_error_cannot_look_like_an_empty_graph(view):
    report = analyze_flow_source("def (")
    result = project_report(report, view, node="n1" if view == "dependencies" else None)
    assert result["status"] == "error" and result["invocations"] is None
    assert result["gaps"] == report["completeness"]
    assert result["codes"] == ["SYNTAX_ERROR"]
    assert result.get("nodes") is None and result.get("edges") is None
