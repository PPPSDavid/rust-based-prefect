"""Small deterministic workflow generators with independent relational oracles."""

from itertools import product
from textwrap import indent

import pytest
from dagprism.contracts.analysis import dumps

from dagprism import analyze_flow_source

HEADER = """from prefect import task, flow
@task(name="same")
def a(x): return x
@task(name="same")
def b(x): return x
@flow
def pipeline(items):
"""


def report(body):
    return analyze_flow_source(HEADER + indent(body, "    "))


def signature(r):
    nodes = r["graph"]["nodes"]
    return (
        r["summary"],
        [(n["definition_id"], n["id"], n["expansion"]) for n in nodes],
        [(e["from"], e["to"], e["kind"], e["binding"]) for e in r["graph"]["edges"]],
    )


@pytest.mark.parametrize("size", range(1, 6))
def test_submit_chains_preserve_definition_equivalence_and_renaming(size):
    for calls in product("ab", repeat=size):

        def chain(prefix):
            rows = [f"{prefix}0 = 1"]
            for index, task in enumerate(calls):
                rows.append(f"{prefix}{index + 1} = {task}.submit({prefix}{index})")
            return "\n".join(rows)

        body = chain("x")
        r = report(body)
        assert r["status"] == "complete"
        assert dumps(r) == dumps(report(body))
        assert signature(r) == signature(report(chain("renamed")))
        summary, nodes, edges = signature(r)
        assert summary["planned_task_invocations"] == size
        assert summary["resolved_task_definitions"] == len(set(calls))
        assert len(nodes) == len({node[1] for node in nodes}) == size
        for i, j in product(range(size), repeat=2):
            assert (nodes[i][0] == nodes[j][0]) == (calls[i] == calls[j])
        assert edges == [
            (a[1], b[1], "data", "direct") for a, b in zip(nodes, nodes[1:])
        ]


@pytest.mark.parametrize("step", [-3, -1, 1, 3])
def test_map_totals_follow_python_range_and_unknown_width_abstains(step):
    for start, stop in product((-5, 0, 4), repeat=2):
        body = f"xs = a.map(range({start}, {stop}, {step}))\nb.map(xs)"
        r = report(body)
        width = len(range(start, stop, step))
        assert r["status"] == "complete"
        assert r["summary"]["planned_task_invocations"] == 2 * width
        assert [n["expansion"]["cardinality"] for n in r["graph"]["nodes"]] == [
            width,
            width,
        ]
        assert [e["binding"] for e in r["graph"]["edges"]] == ["pairwise"]
        dynamic = report(body.replace(f", {stop},", ", items,"))
        assert dynamic["status"] == "partial"
        assert dynamic["summary"]["planned_task_invocations"] is None
        assert dynamic["completeness"]["cardinality"] == "partial"
