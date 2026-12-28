"""Same-file Python functions are call contexts, never implicit tasks."""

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


def analyze(helpers, body, framework="prefect", **kwargs):
    module = "prefect" if framework == "prefect" else "prefect_compat"
    source = f"""from {module} import flow, task
@task
def t(x): return x
{helpers}
@flow
def pipeline(items):
""" + indent(body, "    ")
    report = analyze_flow_source(source, framework=framework, **kwargs)
    SCHEMA.validate(report)
    return report


def codes(r):
    return {d["code"] for d in r["diagnostics"]}


@pytest.mark.parametrize("framework", ["prefect", "ironflow"])
def test_repeated_helper_preserves_context_and_data(framework):
    r = analyze(
        "def stage(x): return t.submit(x)",
        "x=stage(1); y=stage(x); t.submit(y)",
        framework,
    )
    assert r["status"] == "complete"
    a, b, c = r["graph"]["nodes"]
    assert [n["id"] for n in (a, b, c)] == ["n1", "n2", "n3"]
    assert a["definition_id"] == b["definition_id"] == c["definition_id"]
    assert a["location"] == b["location"] == {"line": 4, "column": 22}
    assert a["extensions"]["python"]["call_path"] == [{"line": 7, "column": 7}]
    assert b["extensions"]["python"]["call_path"] == [{"line": 7, "column": 19}]
    assert "extensions" not in c
    assert [(e["from"], e["to"]) for e in r["graph"]["edges"]] == [
        ("n1", "n2"),
        ("n2", "n3"),
    ]


def test_nested_alias_and_argument_binding():
    r = analyze(
        """def inner(x, /, *, n=3): return t.map(range(n))
def outer(y): return inner(y)
alias=outer""",
        "a=alias(y=1); t.map(a)",
    )
    assert r["summary"]["planned_task_invocations"] == 6
    assert r["graph"]["edges"][0]["binding"] == "pairwise"
    assert [
        x["line"] for x in r["graph"]["nodes"][0]["extensions"]["python"]["call_path"]
    ] == [9, 5]


def test_plain_functions_do_not_create_nodes():
    r = analyze(
        "def clean(x): return x + 1\ndef extract(): return 1", "clean(extract())"
    )
    assert r["status"] == "complete"
    assert r["summary"]["planned_task_invocations"] == 0


def test_helper_scope_isolated_and_return_stops_extraction():
    r = analyze("def h():\n x=t.submit(1)\n return x\n t(2)", "t=items; x=h(); h()")
    assert r["status"] == "complete"
    assert len(r["graph"]["nodes"]) == 2
    assert not r["graph"]["edges"]


def test_helper_parameter_hides_task():
    r = analyze("def h(t): return t(1)", "h(items); t(2)")
    assert "UNRESOLVED_CALL" in codes(r)
    assert len(r["graph"]["nodes"]) == 1


def test_mutation_invalidates_shared_alias():
    r = analyze("def h(x): x.append(1)", "xs=[0]; h(xs); t.map(xs)")
    assert r["graph"]["nodes"][0]["expansion"]["cardinality"] is None


def test_result_and_wait_propagate():
    r = analyze("def h(x): return x.result()", "x=t.submit(1); t.submit(h(x))")
    assert {e["kind"] for e in r["graph"]["edges"]} == {"data", "precedence"}


@pytest.mark.parametrize(
    "helper",
    [
        "async def h(): return t(1)",
        "def h(): t(1); yield 1",
        "def h():\n while True: t(1)",
        "def h(*args): t(1)",
        "def h(x=[]): t(1)",
        "def h():\n global t\n t(1)",
    ],
)
def test_unsupported_helpers_are_opaque(helper):
    r = analyze(helper, "h()")
    assert "UNSUPPORTED_HELPER" in codes(r)
    assert not r["graph"]["nodes"]


@pytest.mark.parametrize(
    "args", ["", "1,2", "x=1", "1,bad=3", "*items", "**items", "1,y=2,y=3"]
)
def test_bad_or_unpacked_arguments(args):
    r = analyze("def h(x, /, *, y=1): t(x)", f"h({args})")
    assert "UNRESOLVED_HELPER_ARGUMENTS" in codes(r)
    assert not r["graph"]["nodes"]


@pytest.mark.parametrize("helper", ["def h(): h()", "def h(): g()\ndef g(): h()"])
def test_recursion_is_partial(helper):
    r = analyze(helper, "h(); t(1)")
    assert "RECURSIVE_HELPER" in codes(r)
    assert r["summary"]["planned_task_invocations"] is None
    assert len(r["graph"]["nodes"]) == 1


def test_bounded_expansion_without_graph_nodes():
    defs = ["def h0(): pass"] + [
        f"def h{i}(): h{i - 1}(); h{i - 1}()" for i in range(1, 16)
    ]
    r = analyze("\n".join(defs), "h15()", limits=AnalysisLimits(max_ast_nodes=500))
    assert "ANALYSIS_LIMIT_EXCEEDED" in codes(r)


def test_node_limit_applies_across_contexts():
    r = analyze("def h(): t(1)", "h(); h()", limits=AnalysisLimits(max_graph_nodes=1))
    assert r["status"] == "error"
    assert "ANALYSIS_LIMIT_EXCEEDED" in codes(r)


def test_helper_factory_calls_do_not_conflate_distinct_wrappers():
    r = analyze(
        "def a(): pass\ndef b(): pass\ndef wrap(fn): return task()(fn)",
        "x=wrap(a); y=wrap(b); x(); y(); x()",
    )
    first, second, third = r["graph"]["nodes"]
    assert first["definition_id"] == third["definition_id"] != second["definition_id"]
    assert [n["name"] for n in (first, second, third)] == ["a", "b", "a"]


def test_ordinary_function_methods_are_not_tasks():
    r = analyze("def h(): t(1)", "h.submit(); h.map([1]); t.submit(1)")
    assert "UNRESOLVED_CALL" in codes(r)
    assert len(r["graph"]["nodes"]) == 1


def test_task_argument_is_not_executed_during_binding():
    r = analyze("def h(fn,x): return fn.submit(x)", "h(t,t(1))")
    assert r["status"] == "complete"
    assert len(r["graph"]["nodes"]) == 2
    assert {e["kind"] for e in r["graph"]["edges"]} == {"data", "precedence"}


def test_rebound_global_cannot_be_resolved_through_helper():
    r = analyze("def h(): t(1)", "global t; t=items; h()")
    assert not r["graph"]["nodes"]


def test_annotation_target_can_hide_execution():
    r = analyze("def h(): t(1).x: int", "h()")
    assert r["status"] == "partial"
    assert r["summary"]["planned_task_invocations"] is None


@pytest.mark.parametrize(
    "definition", ["def g(arg=(h := t)): pass", "@(h := t)\ndef g(): pass"]
)
def test_definition_time_rebinding_invalidates_helper(definition):
    r = analyze("def h(x): return 1\n" + definition, "h(1)")
    assert "UNRESOLVED_CALL" in codes(r)
    assert r["status"] == "partial"
