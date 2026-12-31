"""Static subsets reduced from PrefectHQ's greeting and asset examples."""

import pytest

from dagprism import analyze_flow_source, analyze_flow_sources

ASSETS = """from prefect import flow
from prefect.assets import Asset as A, materialize as make
raw = A(key="demo://raw")
@make(raw)
def fetch(): return 1
@make("demo://clean", name="normalize")
def clean(x): return x
@flow
def pipeline():
    return clean(fetch())
"""


def test_materializations_are_task_sites():
    r = analyze_flow_source(ASSETS)
    assert r["status"] == "complete"
    assert r["summary"]["planned_task_invocations"] == 2
    assert [d["name"] for d in r["graph"]["definitions"]] == ["fetch", "normalize"]
    assert {e["kind"] for e in r["graph"]["edges"]} == {"precedence", "data"}
    assert all(n["invocation"] == "blocking" for n in r["graph"]["nodes"])


@pytest.mark.parametrize(
    "change",
    [
        ("from prefect.assets", "from local.assets"),
        ("@make(raw)", "make = other\n@make(raw)"),
        ("@make(raw)", "@make(*assets)"),
        ("@make(raw)", "@make(raw, name=config)"),
        ("@make(raw)", "@make(raw, by=other)"),
        ("@make(raw)", "@make(unknown)"),
    ],
)
def test_ambiguous_materialization_does_not_invent_task(change):
    r = analyze_flow_source(ASSETS.replace(*change))
    assert r["status"] == "partial"
    assert all(n["name"] != "fetch" for n in r["graph"]["nodes"])


def test_ironflow_does_not_claim_prefect_assets():
    r = analyze_flow_source(
        ASSETS.replace("from prefect import", "from prefect_compat import"),
        framework="ironflow",
    )
    assert r["status"] == "partial" and not r["graph"]["nodes"]


GREETING = """from prefect import flow, task
@task
def step(x): return x
@flow
def hello(name="Marvin"):
    print("Welcome")
    print(f"Hello, {name}!")
"""


def test_simple_print_does_not_obscure_an_empty_flow():
    r = analyze_flow_source(GREETING)
    assert r["status"] == "complete"
    assert r["summary"]["planned_task_invocations"] == 0


def test_shadowed_print_stays_a_task():
    r = analyze_flow_source(
        GREETING.replace("@flow", "print = step\n@flow").split("    print(f")[0]
    )
    assert r["summary"]["planned_task_invocations"] == 1


@pytest.mark.parametrize(
    "body", ['f"{step(name)}"', 'f"{name:{step(name)}}"', 'f"{name}", file=sink']
)
def test_dynamic_print_arguments_are_not_silenced(body):
    r = analyze_flow_source(GREETING.replace('f"Hello, {name}!"', body))
    assert r["status"] == "partial" and r["diagnostics"]


def test_project_does_not_export_unbound_builtin_print():
    r = analyze_flow_sources(
        {"main.py": "from other import print\n" + GREETING, "other.py": ""},
        entry_file="main.py",
    )
    assert r["status"] == "partial"


def test_greeting_does_not_accept_unresolved_globals():
    r = analyze_flow_source("name = unknown\n" + GREETING.replace('name="Marvin"', ""))
    assert r["status"] == "partial"


def test_conditional_wildcard_may_shadow_print():
    result = analyze_flow_sources(
        {
            "helpers.py": "from prefect import task\n@task\ndef print(msg): pass",
            "main.py": "from prefect import flow\nif True:\n    from helpers import *\n@flow\ndef pipeline():\n    print('message')",
        },
        entry_file="main.py",
    )
    assert result["status"] != "complete"
