"""Bounded Python control flow. One static site may execute many times."""

import json
from importlib.resources import files
from textwrap import indent

import pytest
from jsonschema import Draft202012Validator

from dagprism import AnalysisLimits, analyze_flow_source, analyze_flow_sources

SCHEMA = Draft202012Validator(
    json.loads(
        files("dagprism").joinpath("contracts", "analysis-0.1.schema.json").read_text()
    )
)


def analyze(body, framework="prefect", prefix="", **kwargs):
    module = "prefect" if framework == "prefect" else "prefect_compat"
    source = f"""from {module} import task,flow
@task
def t(x=0): return x
{prefix}
@flow
def pipeline(flag,items):
""" + indent(body, "    ")
    r = analyze_flow_source(source, framework=framework, **kwargs)
    SCHEMA.validate(r)
    return r


def total(r):
    return r["summary"]["planned_task_invocations"]


def codes(r):
    return {d["code"] for d in r["diagnostics"]}


@pytest.mark.parametrize("framework", ["prefect", "ironflow"])
@pytest.mark.parametrize("seq", ["range(3)", "range(5,-1,-2)", "[1,2,3]", "(1,2,3)"])
def test_p10_map_in_loop(framework, seq):
    r = analyze(f"for i in {seq}: t.map([i,i])", framework)
    assert r["status"] == "complete" and total(r) == 6
    (node,) = r["graph"]["nodes"]
    assert node["repetitions"] == 3 and node["expansion"]["cardinality"] == 2


def test_p08_unknown_guard_does_not_change_map_size():
    r = analyze("if flag: t.map(range(500))\nelse: t.submit(1)\nt.submit(2)")
    a, b, c = r["graph"]["nodes"]
    assert a["reachability"] == b["reachability"] == "conditional"
    assert c["reachability"] == "unconditional"
    assert a["expansion"]["cardinality"] == 500
    assert total(r) is None and not r["graph"]["edges"]


@pytest.mark.parametrize("test", ["True", "not False", "YES", "not NO"])
def test_static_selection_ignores_dead_calls(test):
    r = analyze(f"if {test}: t.submit(1)\nelse: missing()", prefix="YES=True\nNO=False")
    assert r["status"] == "complete" and total(r) == 1


def test_known_return_and_dead_branch():
    r = analyze("if False: missing()\nelif True: return t(1)\nt(2)")
    assert total(r) == 1


def test_branch_futures_and_barriers_are_isolated():
    r = analyze("a=t.submit(1)\nif flag:\n x=t(a)\nelse:\n x=t.submit(a)\nt.submit(x)")
    assert [(e["from"], e["to"]) for e in r["graph"]["edges"]] == [
        ("n1", "n2"),
        ("n1", "n3"),
    ]
    assert r["completeness"]["dependencies"] == "partial"


def test_condition_call_runs_once_outside_branches():
    r = analyze("if t(1): t.submit(2)\nelse: t.submit(3)")
    assert [n["reachability"] for n in r["graph"]["nodes"]] == [
        "unconditional",
        "conditional",
        "conditional",
    ]
    assert [(e["from"], e["to"]) for e in r["graph"]["edges"]] == [
        ("n1", "n2"),
        ("n1", "n3"),
    ]


def test_p11_loop_carried_future():
    r = analyze("x=t.submit(1)\nfor i in range(3): x=t.submit(x)")
    assert total(r) == 4
    assert "LOOP_CARRIED_DEPENDENCY" in codes(r)
    assert r["completeness"]["dependencies"] == "partial"
    assert not r["graph"]["edges"]


def test_local_chain_in_loop_preserves_data():
    r = analyze("for i in range(2):\n x=t.submit(i)\n t.submit(x)")
    assert total(r) == 4 and r["status"] == "complete"
    (edge,) = r["graph"]["edges"]
    assert edge["kind"] == "data" and edge["binding"] == "direct"


def test_blocking_order_is_not_represented_as_self_loop():
    r = analyze("for i in range(2): t(i)")
    assert total(r) == 2 and not r["graph"]["edges"]
    assert r["completeness"]["dependencies"] == "partial"


@pytest.mark.parametrize("seq", ["range(0)", "[]", "()", "range(1,2,-1)"])
def test_empty_loop_skip(seq):
    r = analyze(f"x=t.submit(1)\nfor i in {seq}: x=missing()\nt.submit(x)")
    assert total(r) == 2 and len(r["graph"]["edges"]) == 1


def test_one_iteration_preserves_bindings():
    r = analyze("for i in [3]: x=t.map(range(i))\nt.map(x)")
    assert total(r) == 6 and r["graph"]["edges"][0]["binding"] == "pairwise"


def test_nested_billion_sites_stay_compact():
    r = analyze(
        "for i in range(1000000):\n for j in range(1000): t.map(range(4))",
        limits=AnalysisLimits(max_graph_nodes=1),
    )
    assert total(r) == 4_000_000_000
    assert len(r["graph"]["nodes"]) == 1


def test_unknown_loop_has_no_invented_trip_count():
    r = analyze("for i in items: t.map([1,2])")
    (n,) = r["graph"]["nodes"]
    assert n["repetitions"] is None and n["expansion"]["cardinality"] == 2
    assert total(r) is None and "UNKNOWN_REPETITIONS" in codes(r)


def test_variable_inner_trip_count_is_unknown():
    r = analyze("for i in range(5):\n for j in range(i): t.submit(j)")
    assert total(r) is None and r["graph"]["nodes"][0]["repetitions"] is None


def test_loop_rebinding_is_not_last_iteration_proof():
    r = analyze("for i in range(3): x=t.submit(i)\nt.submit(x)")
    assert total(r) == 4 and not r["graph"]["edges"]
    assert r["completeness"]["dependencies"] == "partial"


def test_oversized_nested_count_is_json_safe():
    r = analyze("for i in range(9007199254740992): t.submit(i)")
    assert total(r) is None and "REPETITIONS_OUT_OF_RANGE" in codes(r)


@pytest.mark.parametrize(
    "body",
    [
        "while flag: t(1)",
        "for i in items:\n t(i)\n break",
        "for i in items: continue",
        "for i in items: return t(i)",
        "for x,y in items: t(x)",
    ],
)
def test_unsupported_paths_partial(body):
    r = analyze(body)
    assert total(r) is None and "UNSUPPORTED_CONTROL_FLOW" in codes(r)


def test_project_helper_in_loop():
    r = analyze_flow_sources(
        {
            "main.py": "from prefect import flow\nfrom jobs import run\n@flow\ndef f():\n for i in range(3): run(True)",
            "jobs.py": "from prefect import task\n@task\ndef t(x): pass\ndef run(flag):\n if flag:\n  for j in range(2): t.submit(j)",
        },
        entry_file="main.py",
    )
    SCHEMA.validate(r)
    assert total(r) == 6
    (n,) = r["graph"]["nodes"]
    assert (
        n["location"]["file"] == "jobs.py"
        and n["extensions"]["python"]["call_path"][0]["file"] == "main.py"
    )


def test_loop_input_is_reused_across_visits():
    r = analyze("seed=t.submit(0)\nfor i in range(3): t.submit(seed)")
    assert total(r) == 4
    (edge,) = r["graph"]["edges"]
    assert edge["binding"] == "broadcast"


def test_outer_map_not_paired_once_across_multiple_visits():
    r = analyze("xs=t.map([1,2])\nfor i in range(2): t.map(xs)")
    assert total(r) == 6
    (edge,) = r["graph"]["edges"]
    assert edge["binding"] == "unknown"


def test_conditional_helper_exit_does_not_bind_final_return():
    r = analyze(
        "t.submit(h(flag))",
        prefix="def h(flag):\n if flag: return t.submit(1)\n return t.submit(2)",
    )
    assert r["status"] == "partial"
    assert r["graph"]["nodes"][-1]["reachability"] == "unconditional"
    assert not r["graph"]["edges"]


def test_unknown_guard_inside_loop_keeps_per_visit_width():
    r = analyze("for i in range(3):\n if flag: t.map([1,2])")
    (n,) = r["graph"]["nodes"]
    assert n["reachability"] == "conditional" and n["repetitions"] == 3
    assert total(r) is None and n["expansion"]["cardinality"] == 2


def test_task_site_after_known_continue_is_not_assumed():
    r = analyze("for i in range(4):\n if flag: continue\n t(i)")
    assert total(r) is None and not r["graph"]["nodes"]


def test_unknown_condition_cannot_leak_a_constant_to_other_arm():
    r = analyze("x=False\nif flag: x=True\nelse:\n if x: t(1)\nif x: t(2)")
    assert len(r["graph"]["nodes"]) == 1
    assert r["graph"]["nodes"][0]["reachability"] == "conditional"


def test_loop_container_mutation_is_partial():
    r = analyze("xs=[1,2]\nfor i in xs:\n xs.append(i)\n t.submit(i)")
    assert total(r) is None and "LOOP_MUTATION" in codes(r)


def test_fresh_list_per_iteration_does_not_mutate_the_iterable():
    r = analyze("for i in range(3): t.submit([i])")
    assert total(r) == 3 and r["status"] == "complete"


def test_repeated_sequence_scans_are_bounded():
    body = "xs=[" + "0," * 200 + "]\n" + "for i in xs: pass\n" * 50
    r = analyze(body, limits=AnalysisLimits(max_ast_nodes=600, max_graph_edges=0))
    assert "ANALYSIS_LIMIT_EXCEEDED" in codes(r)


def test_outer_seed_is_not_globally_broadcast_to_an_inner_loop():
    r = analyze(
        "for i in range(2):\n seed=t.submit(i)\n for j in range(3): t.submit(seed)"
    )
    assert total(r) == 8 and r["graph"]["edges"][0]["binding"] == "unknown"


def test_conditional_helper_boolean_cannot_remove_a_live_task():
    r = analyze(
        "if pick(flag): t.submit(1)",
        prefix="def pick(flag):\n if flag: return True\n return False",
    )
    assert len(r["graph"]["nodes"]) == 1
    assert r["graph"]["nodes"][0]["reachability"] == "conditional"


def test_single_item_list_may_grow_during_iteration():
    r = analyze("xs=[1]\nfor i in xs: t.submit(xs)")
    assert total(r) is None


def test_mutated_iterable_does_not_claim_exact_visits():
    r = analyze("xs=[1,2]\nfor i in xs: t.submit(xs)")
    assert r["graph"]["nodes"][0]["repetitions"] is None


def test_both_arms_return_excludes_dead_tail():
    r = analyze("if flag: return t.submit(1)\nelse: return t.submit(2)\nt.submit(3)")
    assert len(r["graph"]["nodes"]) == 2
    assert total(r) is None


def test_unknown_guard_overflow_does_not_sum_exclusive_arms():
    r = analyze("if flag: t.map(range(9007199254740991))\nelse: t.map(range(1))")
    assert total(r) is None
    assert "TOTAL_OUT_OF_RANGE" not in codes(r)


@pytest.mark.parametrize("count", [0, 1, 3, 1000000])
def test_collect_submissions_without_unrolling(count):
    r = analyze(
        f"xs=[]\nfor i in range({count}): xs.append(t.submit(i))\nreturn t.submit(xs)"
    )
    assert r["status"] == "complete" and total(r) == count + 1
    assert [e["binding"] for e in r["graph"]["edges"]] == (["collect"] if count else [])


@pytest.mark.parametrize(
    "loop",
    [
        "alias=xs\nfor i in range(3): alias.append(t.submit(i))",
        "for i in range(flag): xs.append(t.submit(i))",
        "for i in range(3): xs.append(t.submit(xs))",
        "for i in range(3): xs.append(t.submit(i)); xs.clear()",
        "for i in range(3): xs.append(t.submit(i))\nxs.clear()",
        "for i in range(3): xs.append(t.submit(i))\nfor j in range(2): t.submit(xs)",
    ],
)
def test_unsafe_collection_stays_partial(loop):
    assert analyze(f"xs=[]\n{loop}\nreturn t.submit(xs)")["status"] == "partial"


def test_collection_respects_json_integer_limit():
    r = analyze(
        "xs=[]\nfor i in range(2_000_000_000_000_000_000): xs.append(t.submit(i))\nreturn t.submit(xs)"
    )
    assert r["status"] == "partial" and "REPETITIONS_OUT_OF_RANGE" in codes(r)
