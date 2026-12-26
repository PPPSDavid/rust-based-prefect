"""Characterize the legacy compiler separately from future analysis semantics."""

import subprocess
import sys
from pathlib import Path

from static_planner import compile_and_forecast, compile_flow_source


def test_manifest_is_a_snapshot():
    graph, _ = compile_flow_source("x = a.submit()\nb.submit(x)")
    manifest = graph.as_manifest()
    manifest["nodes"][1]["deps"].clear()
    manifest["nodes"][0]["label"] = "changed"
    assert graph.nodes[1].deps == ["n1"]
    assert graph.nodes[0].label == "a-0"


def test_runtime_names_are_not_resolved_as_symbols_twice():
    graph, _ = compile_flow_source(
        "a.submit()\nb.submit()", task_names={"a": "b", "b": "c"}
    )
    assert [node.label for node in graph.nodes] == ["b-0", "c-0"]


def test_return_preserves_outer_submit_and_keyword_dependencies():
    graph, _ = compile_flow_source(
        "def f():\n x = a.submit()\n return b.submit(c.map([1]), value=x)"
    )
    assert [(n.task_name, n.deps) for n in graph.nodes] == [
        ("a", []),
        ("c", []),
        ("b", ["n1", "n2"]),
    ]


def test_legacy_single_function_and_map_counts():
    for arg in ("range(500)", "load_inputs()"):
        result = compile_and_forecast(
            f"def renamed():\n return clean.map({arg})", "alias"
        )
        assert result["manifest"]["flow_name"] == "alias"
        assert result["forecast"]["task_count"] == 1
        assert result["diagnostics"] == {"warnings": [], "fallback_required": False}


def test_compilation_without_site_packages_or_source_execution():
    program = """import sys
sys.path.insert(0,sys.argv[1])
from static_planner import compile_flow_source
graph, _ = compile_flow_source("raise RuntimeError()\\na.submit()")
assert len(graph.nodes) == 1
assert not {"prefect","prefect_compat","ironflow_engine"} & sys.modules.keys()
"""
    subprocess.run(
        [
            sys.executable,
            "-IS",
            "-c",
            program,
            str(Path(__file__).resolve().parents[1] / "src"),
        ],
        check=True,
    )


def test_reassignment_clears_stale_edges_and_special_targets():
    graph, _ = compile_flow_source("""
x = a.submit()
x = 1
t = deployment_ref("old")
t = gate(name="new")
t.submit(x)
""")
    assert [(node.task_name, node.deps) for node in graph.nodes] == [
        ("a", []),
        ("gate:new", []),
    ]


def test_prefect_syntax_does_not_enable_engine_extensions():
    import ast

    from static_planner.adapters.prefect import parse_statements

    code = 'g = gate(name="wait")\ng.submit()'
    plain, _ = parse_statements(ast.parse(code).body, "flow", {})
    legacy, _ = compile_flow_source(code)
    assert plain.nodes[0].task_name == "g"
    assert legacy.nodes[0].task_name == "gate:wait"


def test_alias_and_result_rebinding_preserve_dependencies():
    graph, _ = compile_flow_source(
        "x = a.submit()\ny = x\nx = x.result()\nb.submit(x)\nc.submit(y)"
    )
    assert [n.deps for n in graph.nodes] == [[], ["n1"], ["n1"]]


def test_nested_wait_for_preserves_both_calls():
    graph, _ = compile_flow_source("def f():\n return b.submit(wait_for=[a.map([1])])")
    assert [(n.task_name, n.deps) for n in graph.nodes] == [("a", []), ("b", ["n1"])]
