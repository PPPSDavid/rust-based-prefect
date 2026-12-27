"""Source-to-contract regression cases for logical dependencies."""

import json
from importlib.resources import files
from textwrap import indent

import pytest
from jsonschema import Draft202012Validator

from dagprism import AnalysisLimits, analyze_flow_source

SCHEMA = Draft202012Validator(
    json.loads(
        files("dagprism").joinpath("contracts", "analysis-0.1.schema.json").read_text()
    )
)


def analyze(body, framework="prefect", **kwargs):
    module = "prefect" if framework == "prefect" else "prefect_compat"
    source = f"""from {module} import task, flow
@task(name='same')
def a(x=0): return x
@task(name='same')
def b(x=0,y=0): return x
@flow
def run(external):
""" + indent(body, "    ")
    report = analyze_flow_source(source, framework=framework, **kwargs)
    SCHEMA.validate(report)
    return report


def edges(report):
    return [
        (int(e["from"][1:]), int(e["to"][1:]), e["kind"], e["binding"])
        for e in report["graph"]["edges"]
    ]


D = (1, 2, "data", "direct")
P = (1, 2, "precedence", "direct")


@pytest.mark.parametrize("framework", ["prefect", "ironflow"])
@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("a.submit(); b.submit()", []),
        ("a.submit(); b()", []),
        ("a(); b()", [P]),
        ("a(); b.submit()", [P]),
        ("a(); b.submit(); b.submit()", [P, (1, 3, "precedence", "direct")]),
        ("a(); b(); a()", [P, (2, 3, "precedence", "direct")]),
        ("b(a())", [D, P]),
        ("b.submit(x=a.submit())", [D]),
        ("f=a.submit(); b.submit(f,f)", [D]),
        ("f=a.submit(); b.submit(f,wait_for=[f,f])", [D, P]),
        ("f=a.submit(); g=f; f=42; b.submit(g)", [D]),
        ("f=a.submit(); g=f; g=42; b.submit(g)", []),
        (
            "f=a.submit(); g=f; f=a.submit(); b.submit(g,f)",
            [(1, 3, "data", "direct"), (2, 3, "data", "direct")],
        ),
        ("f=a.submit(); deps=[f]; b.submit(wait_for=deps)", [P]),
        ("a.submit().result(); b.submit()", [P]),
        ("f=a.submit(); alias=f; b.submit(alias.result())", [D, P]),
        ("f=a.submit(); x=f.result(); b.submit(x)", [D, P]),
        (
            "f=a.submit(); g=a.submit(); f.result(); g.result(); b.submit()",
            [(1, 3, "precedence", "direct"), (2, 3, "precedence", "direct")],
        ),
        (
            "b.submit(a.submit(),y=a.submit())",
            [(1, 3, "data", "direct"), (2, 3, "data", "direct")],
        ),
    ],
)
def test_sites(framework, body, expected):
    report = analyze(body, framework)
    assert report["status"] == "complete", report["diagnostics"]
    assert edges(report) == expected
    assert report["summary"]["edge_count"] == len(expected)


def test_prefect_containers_and_aliases():
    r = analyze("x=a.submit(); y=a.submit(); items=[x, {'key':(x,y)}]; b.submit(items)")
    assert edges(r) == [(1, 3, "data", "direct"), (2, 3, "data", "direct")]
    assert r["status"] == "complete"


def test_ironflow_container_does_not_imply_recursive_resolution():
    r = analyze("x=a.submit(); b.submit([x])", "ironflow")
    assert edges(r) == []
    assert r["completeness"]["dependencies"] == "partial"
    assert r["summary"]["planned_task_invocations"] == 2


@pytest.mark.parametrize(
    "framework,kind", [("prefect", "data"), ("ironflow", "precedence")]
)
def test_second_map_argument(framework, kind):
    r = analyze("x=a.submit(); b.map([1], [x])", framework)
    assert edges(r) == [
        (1, 2, kind, "broadcast" if framework == "ironflow" else "unknown")
    ]
    assert r["completeness"]["dependencies"] == "complete"
    assert r["completeness"]["instance_binding"] == (
        "complete" if framework == "ironflow" else "partial"
    )
    assert r["summary"]["planned_task_invocations"] == 2


def test_map_chain():
    r = analyze("xs=a.map([1,2]); ys=b.map(xs); b.submit(ys,wait_for=xs)")
    assert edges(r) == [
        (1, 2, "data", "pairwise"),
        (1, 3, "precedence", "collect"),
        (2, 3, "data", "collect"),
    ]
    assert r["summary"]["logical_nodes"] == 3
    assert r["completeness"]["dependencies"] == "complete"


def test_unknown_wait_keeps_proven_edges_and_count():
    r = analyze("x=a.submit(); b.submit(wait_for=[external,x])")
    assert edges(r) == [P]
    assert r["completeness"]["dependencies"] == "partial"
    assert r["summary"]["planned_task_invocations"] == 2


@pytest.mark.parametrize(
    "body",
    [
        "x=a.submit(); b.submit(**external)",
        "x=a.submit(); b.submit(*external)",
        "x=a.submit(); b.submit(wait_for=external)",
        "x=a.submit(); b.submit(wait_for=[x.result()])",
        "x=a.submit(); b.submit([x,0][external])",
    ],
)
def test_unresolved_dependency(body):
    r = analyze(body)
    assert r["completeness"]["dependencies"] == "partial"
    assert r["summary"]["planned_task_invocations"] == 2


def test_unknown_result_is_not_a_wait():
    r = analyze("external.result(); b.submit()")
    assert r["status"] == "partial" and not edges(r)


def test_mutated_alias():
    r = analyze("x=a.submit(); items=[x]; alias=items; alias.clear(); b.submit(items)")
    assert r["status"] == "partial" and not edges(r)


def test_edge_location_and_dedup():
    r = analyze("x=a.submit()\nb.submit(x, y=x, wait_for=[x])")
    assert [e["location"] for e in r["graph"]["edges"]] == [
        {"line": 9, "column": 14},
        {"line": 9, "column": 31},
    ]


def test_limit_before_dedup():
    r = analyze("x=a.submit(); b.submit(x,x)", limits=AnalysisLimits(max_graph_edges=1))
    assert r["status"] == "error" and r["graph"] is None
    assert r["diagnostics"][0]["code"] == "ANALYSIS_LIMIT_EXCEEDED"


@pytest.mark.parametrize(
    "body",
    [
        "x=a.submit(); b.submit(wait_for=x)",
        "x=a.submit(); b.submit(wait_for={'k':x})",
        "x=a.submit(); b.map({'k':x})",
        "x=a.submit(); b.map([1], [x], [x])",
        "x=a.submit(); b.map([1], extra=x)",
        "x=a.submit(); b.submit(detach=x)",
    ],
)
def test_ironflow_invalid_or_non_data_inputs(body):
    r = analyze(body, "ironflow")
    assert not edges(r)
    assert r["completeness"]["dependencies"] == "partial"


def test_prefect_state_return_is_not_a_future():
    r = analyze("x=a.submit(return_state=True); b.submit()")
    assert r["completeness"]["dependencies"] == "partial"
    assert not edges(r)


def test_ironflow_coordinator_wait_survives_submit():
    body = "x=a.submit(); b.submit(wait_for=[x]); b.submit()"
    assert edges(analyze(body, "ironflow")) == [P, (1, 3, "precedence", "direct")]
    assert edges(analyze(body)) == [P]


def test_ironflow_gate_and_deployment():
    r = analyze(
        "from prefect_compat import gate, deployment_ref\ng=gate().submit()\ns=deployment_ref('deploy').submit(wait_for=[g])\nb.submit(s)",
        "ironflow",
    )
    assert edges(r) == [P, (1, 3, "precedence", "direct"), (2, 3, "data", "direct")]


def test_blocking_barrier_and_alias_budget():
    r = analyze("a(); b.submit(); b.submit()", limits=AnalysisLimits(max_graph_edges=1))
    assert r["status"] == "error"


def test_shared_subtrees_are_bounded():
    r = analyze("x=[a.submit()]\n" + "x=[x,x]\n" * 1000 + "b.submit(x)")
    assert edges(r) == [D]


def test_no_ordering_from_conditional_block():
    r = analyze("if external: a()\nb.submit()")
    assert r["status"] == "partial" and edges(r) == []


def test_unrelated_alias_is_preserved_after_reassignment():
    r = analyze("x=a.submit(); xs=[x]; ys=xs; xs=[]; b.submit(ys)")
    assert edges(r) == [D]


def test_prefect_wait_on_mapped_group():
    r = analyze("x=a.map([1]); b.map([2], wait_for=x)")
    assert edges(r) == [(1, 2, "precedence", "all_to_all")]


def test_result_with_timeout_is_not_a_proven_wait():
    r = analyze("x=a.submit(); x.result(timeout=1); b.submit()")
    assert r["completeness"]["dependencies"] == "partial"
    assert edges(r) == []


@pytest.mark.parametrize("call", ["b.map([xs])", "b.submit(wait_for=[xs])"])
def test_ironflow_does_not_flatten_mapped_groups(call):
    r = analyze("xs=a.map([1]); " + call, "ironflow")
    assert not edges(r)
    assert r["completeness"]["dependencies"] == "partial"


def test_map_zip_inputs_are_paired():
    r = analyze("xs=a.map([1]); ys=a.map([1]); b.map(xs,ys)")
    assert edges(r) == [(1, 3, "data", "pairwise"), (2, 3, "data", "pairwise")]
    assert r["summary"]["planned_task_invocations"] == 3


@pytest.mark.parametrize(
    "args", ["[1], [x], wait_for=[x]", "*external, [x]", "values=[1], extra=x"]
)
def test_ambiguous_ironflow_map_parameters(args):
    r = analyze(f"x=a.submit(); b.map({args})", "ironflow")
    assert r["completeness"]["dependencies"] == "partial"
    assert not edges(r)


def test_unmodified_external_argument_and_result_alias():
    r = analyze("x=a.submit(external); y=x.result(); b.submit({'key': y})")
    assert edges(r) == [D, P]
    assert r["status"] == "complete"


def test_ironflow_direct_wait_for_is_an_ordinary_argument():
    r = analyze("x=a.submit(); b(wait_for=x)", "ironflow")
    assert edges(r) == [D]


def test_map_names_are_not_instances():
    r = analyze("xs=a.map([1,2]); ys=a.map([3,4])")
    assert edges(r) == [] and r["completeness"]["dependencies"] == "complete"
    assert all(node["expansion"]["cardinality"] == 2 for node in r["graph"]["nodes"])
