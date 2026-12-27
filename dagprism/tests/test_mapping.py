"""Static expansion and instance correspondence are independent facts."""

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


def analyze(body, framework="prefect", prefix="", **kwargs):
    package = "prefect" if framework == "prefect" else "prefect_compat"
    source = f"""from {package} import task, flow
{prefix}
@task
def t(x=0,y=0,z=0): return x
@flow
def f(items):
""" + indent(body, "    ")
    r = analyze_flow_source(source, framework=framework, **kwargs)
    SCHEMA.validate(r)
    return r


def counts(r):
    return [n["expansion"]["cardinality"] for n in r["graph"]["nodes"]]


def bindings(r):
    return [e["binding"] for e in r["graph"]["edges"]]


def codes(r):
    return {d["code"] for d in r["diagnostics"]}


@pytest.mark.parametrize("framework", ["prefect", "ironflow"])
@pytest.mark.parametrize(
    "expr,size",
    [
        ("[]", 0),
        ("()", 0),
        ("[1,2,3]", 3),
        ("(1,2)", 2),
        ("[items,items]", 2),
        ("range(10)", 10),
        ("range(2,10,2)", 4),
        ("range(10,0,-2)", 5),
        ("range(0,10,-1)", 0),
        ("range(-2,3)", 5),
        ("range(-1)", 0),
        ("range(0)", 0),
        ("range(9,2,-3)", 3),
    ],
)
def test_known_sizes(framework, expr, size):
    r = analyze(f"t.map({expr})", framework)
    assert counts(r) == [size]
    assert r["status"] == "complete"
    assert r["summary"]["planned_task_invocations"] == size


def test_repeated_and_empty_sites():
    r = analyze("t.submit(); t.submit(); t.submit(); t.map([1,2,3])")
    assert r["summary"]["planned_task_invocations"] == 6
    assert r["summary"]["resolved_task_definitions"] == 1
    assert counts(analyze("x=t.map([]); t.map(x); t.submit()")) == [0, 0, 1]


@pytest.mark.parametrize(
    "body,expected",
    [
        ("xs=[1,2]; ys=xs; xs=[]; t.map(ys); t.map(xs)", [2, 0]),
        ("n=7; step=-2; xs=range(n,0,step); t.map(xs)", [4]),
        ("xs=[1,2]; ys=xs; ys.append(3); t.map(xs)", [None]),
        ("xs=[1,2]; helper(xs); t.map(xs)", [None]),
        ("xs=t.map([1]); xs.clear(); t.map(xs)", [1, None]),
        ("xs=[1]; xs[0]=2; t.map(xs)", [None]),
        ("xs=[1,*items]; t.map(xs)", [None]),
        ("range=items; t.map(range(7))", [None]),
        ("t.map(range(7)); range=items", [None]),
        ("x=t.submit(); t.map(x)", [1, None]),
        ("t.map(items)", [None]),
        ("t.map(range(items))", [None]),
        ("t.map(load())", [None]),
        ("t.map({1,1})", [None]),
        ("t.map([x for x in items])", [None]),
    ],
)
def test_value_flow(body, expected):
    r = analyze(body)
    assert counts(r) == expected
    if None in expected:
        assert r["summary"]["planned_task_invocations"] is None
        assert r["status"] == "partial"


@pytest.mark.parametrize(
    "body,code",
    [
        ("t.map(range(0,10,0))", "INVALID_RANGE"),
        ("t.map(range(9007199254740992))", "CARDINALITY_OUT_OF_RANGE"),
        ("t.map([1,2],[3,4,5])", "MAP_LENGTH_MISMATCH"),
        ("t.map([1],y=[],z=items)", "MAP_LENGTH_MISMATCH"),
        ("t.map(42,'text')", "MAP_MISSING_ITERABLE"),
    ],
)
def test_diagnostic_keeps_graph(body, code):
    r = analyze(body)
    assert code in codes(r)
    assert r["status"] == "partial" and counts(r) == [None]
    assert next(d for d in r["diagnostics"] if d["code"] == code)["location"]


@pytest.mark.parametrize(
    "args,expected,strategy",
    [
        ("[1,2], [3,4]", 2, "zip"),
        ("[1,2], y=(3,4), z=5", 2, "zip"),
        ("[1,2], y='text'", 2, "map"),
        ("[1,2], y=items", None, "unknown"),
        ("[], []", 0, "zip"),
        ("[1,2], y=unmapped([1])", 2, "map"),
        ("[1,2], wait_for=[]", 2, "map"),
    ],
)
def test_prefect_arguments(args, expected, strategy):
    r = analyze(f"t.map({args})", prefix="from prefect import unmapped")
    assert r["graph"]["nodes"][0]["expansion"] == {
        "strategy": strategy,
        "cardinality": expected,
    }


@pytest.mark.parametrize(
    "prefix,wrapper",
    [
        ("import prefect as pf", "pf.unmapped"),
        ("from prefect import unmapped as u", "u"),
    ],
)
def test_unmapped_preserves_lineage(prefix, wrapper):
    r = analyze(f"x=t.submit(); t.map([1,2], {wrapper}(x))", prefix=prefix)
    assert r["status"] == "complete"
    assert bindings(r) == ["broadcast"]
    assert counts(r) == [1, 2]


def test_unknown_wrapper():
    r = analyze("t.map([1,2], unmapped(items))", prefix="from another import unmapped")
    assert counts(r) == [None] and "UNRESOLVED_IMPORT" in codes(r)


def test_dynamic_size_still_proves_pairing():
    r = analyze("a=t.map(items); b=t.map(a); t.submit(b)")
    assert counts(r) == [None, None, 1]
    assert bindings(r) == ["pairwise", "collect"]
    assert r["completeness"]["instance_binding"] == "complete"
    assert r["completeness"]["cardinality"] == "partial"


def test_million_items_in_three_sites():
    r = analyze(
        "a=t.map(range(1_000_000)); b=t.map(a); t.submit(b)",
        limits=AnalysisLimits(max_graph_nodes=3, max_graph_edges=2),
    )
    assert r["status"] == "complete"
    assert r["summary"]["planned_task_invocations"] == 2_000_001
    assert bindings(r) == ["pairwise", "collect"]


def test_large_range_is_not_materialized():
    r = analyze("t.map(range(1_000_000_000))")
    assert counts(r) == [10**9]
    assert len(json.dumps(r)) < 2000


def test_total_overflow():
    r = analyze("t.map(range(9007199254740991)); t.submit()")
    assert counts(r) == [2**53 - 1, 1]
    assert "TOTAL_OUT_OF_RANGE" in codes(r)
    assert r["summary"]["planned_task_invocations"] is None


def test_group_wait_is_not_pairing():
    r = analyze("x=t.map([1,2]); t.map(x, wait_for=x)")
    assert bindings(r) == ["pairwise", "all_to_all"]


def test_distinct_bindings_on_same_data_relation():
    r = analyze(
        "x=t.map([1,2]); t.map(x,unmapped(x))", prefix="from prefect import unmapped"
    )
    assert counts(r) == [2, 2] and bindings(r) == ["unknown"]
    assert r["completeness"]["instance_binding"] == "partial"


def test_known_zip_mismatch_never_creates_invalid_ir():
    r = analyze("x=t.map([1,2]); t.map(x,[1])")
    assert counts(r) == [2, None]
    assert "MAP_LENGTH_MISMATCH" in codes(r)
    assert bindings(r) == ["unknown"]


def test_positional_wait_is_not_zipped():
    r = analyze("x=t.map([1]); t.map([1,2],x)", "ironflow")
    assert counts(r) == [1, 2] and bindings(r) == ["all_to_all"]


def test_ironflow_keyword_values():
    r = analyze("x=t.map(values=[1]); t.map(values=x)", "ironflow")
    assert counts(r) == [1, 1] and bindings(r) == ["pairwise"]


def test_partial_indexed_input_is_not_broadcast():
    r = analyze("x=t.submit(); t.map([x,1])")
    assert counts(r) == [1, 2] and bindings(r) == ["unknown"]


@pytest.mark.parametrize(
    "body",
    [
        "xs=[1]; alias=xs; t(alias); t.map(xs)",
        "xs=[1]; t.submit(xs); t.map(xs)",
        "xs=[1]; t([xs]); t.map(xs)",
    ],
)
def test_mutable_inputs_escape_to_tasks(body):
    r = analyze(body, "ironflow")
    assert counts(r) == [1, None]
    assert "MUTATED_INPUT" in codes(r)


def test_range_with_task_bound_remains_partial():
    r = analyze("n=t.submit().result(); t.map(range(n))")
    assert r["completeness"]["dependencies"] == "partial"
    assert counts(r) == [1, None]


def test_range_zero_step_dynamic_stop():
    assert "INVALID_RANGE" in codes(analyze("t.map(range(0,items,0))"))


def test_range_with_module_constant():
    assert counts(analyze("t.map(range(N))", prefix="N=4")) == [4]


def test_unknown_unpacked_map():
    r = analyze("t.map([1,2], **items)")
    assert counts(r) == [None] and r["status"] == "partial"


def test_range_exceeding_platform_integer_with_small_size():
    assert counts(
        analyze("t.map(range(1000000000000000000000,1000000000000000000004))")
    ) == [4]


def test_shadowed_unmapped():
    r = analyze(
        "u=items; t.map([1,2], u([3]))", prefix="from prefect import unmapped as u"
    )
    assert counts(r) == [None] and "UNRESOLVED_CALL" in codes(r)


def test_unmapped_oversized_range_does_not_affect_cardinality():
    r = analyze(
        "xs=range(9007199254740992); t.map([1],unmapped(xs))",
        prefix="from prefect import unmapped",
    )
    assert r["summary"]["planned_task_invocations"] == 1
    assert "CARDINALITY_OUT_OF_RANGE" not in codes(r)


def test_invalid_zip_does_not_prove_downstream_pairing():
    r = analyze("a=t.map([1],[1,2]); t.map(a)")
    assert bindings(r) == ["unknown"]
