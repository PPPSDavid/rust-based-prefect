"""Public single-file API, including the E01–E07 entrypoint cases."""

import json
import os
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from dagprism import AnalysisLimits, analyze_flow_source

VALIDATOR = Draft202012Validator(
    json.loads(
        files("dagprism").joinpath("contracts", "analysis-0.1.schema.json").read_text()
    )
)
BASE = """from prefect import flow, task
@task(name="wash")
def clean(x=1): return x
@flow(name="Example")
def run():
"""
MULTI = BASE + " clean()\n@flow\ndef other(): run()\n"


def check(source, **kwargs):
    report = analyze_flow_source(source, **kwargs)
    VALIDATOR.validate(report)
    return report


def codes(report):
    return {item["code"] for item in report["diagnostics"]}


def test_alias_rebinding_nested_calls_and_custom_names():
    source = """import prefect as pf
from prefect import task as make
@make(name='dup')
def first(): pass
@pf.task(name='dup')
def second(x): pass
alias = first
@pf.flow(name='public')
def start():
    local = alias
    local()
    local = second
    return local.submit(first.submit())
"""
    r = check(source, filename="flow.py")
    assert r["source"]["entrypoint"] == "start"
    assert r["graph"]["name"] == "public"
    a, b, c = r["graph"]["nodes"]
    assert a["definition_id"] == b["definition_id"] != c["definition_id"]
    assert len({n["id"] for n in (a, b, c)}) == 3
    assert [n["name"] for n in (a, b, c)] == ["dup"] * 3
    assert [n["invocation"] for n in (a, b, c)] == [
        "blocking",
        "submitted",
        "submitted",
    ]
    assert r["summary"]["planned_task_invocations"] == 3
    assert r["summary"]["resolved_task_definitions"] == 2
    assert r["completeness"]["identity"] == "complete"
    assert r["status"] == "complete"
    assert r["summary"]["edge_count"] == 3


@pytest.mark.parametrize(
    "body",
    [
        "",
        " run()\n other()",
        " if flag: run()",
        " main()",
        " globals()[name]()",
        " run(other())",
    ],
)
def test_ambiguous(body):
    r = check(MULTI + ('if __name__ == "__main__":\n' + body if body else ""))
    assert r["graph"] is None and codes(r) == {"AMBIGUOUS_ENTRYPOINT"}


def test_guard_and_explicit_precedence():
    source = MULTI + 'if __name__ == "__main__":\n other()'
    assert check(source)["source"]["entrypoint"] == "other"
    assert check(source, entrypoint="run")["graph"]["name"] == "Example"
    assert codes(check(source, entrypoint="Example")) == {"ENTRYPOINT_NOT_FOUND"}


@pytest.mark.parametrize(
    "source,code",
    [
        ("def broken(", "SYNTAX_ERROR"),
        ("def run(): pass", "ENTRYPOINT_NOT_FOUND"),
        ("from foreign import flow\n@flow\ndef run(): pass", "ENTRYPOINT_NOT_FOUND"),
        (
            "from prefect import flow\nflow = custom\n@flow\ndef run(): pass",
            "ENTRYPOINT_NOT_FOUND",
        ),
    ],
)
def test_errors(source, code):
    r = check(source)
    assert r["status"] == "error" and code in codes(r)


@pytest.mark.parametrize(
    "body,code",
    [
        ("clean(); clean = other", "UNBOUND_LOCAL_SYMBOL"),
        ("alias=clean; alias=other; alias.submit()", "UNRESOLVED_CALL"),
        ("executor.submit(clean)", "UNRESOLVED_CALL"),
        ("while flag: clean()", "UNSUPPORTED_CONTROL_FLOW"),
        ("from jobs import work as w; w.submit()", "UNRESOLVED_IMPORT"),
        ("import jobs as j; j.work()", "UNRESOLVED_IMPORT"),
        ("helper()", "UNRESOLVED_CALL"),
    ],
)
def test_uncertain(body, code):
    r = check(BASE + " " + body)
    assert code in codes(r)
    assert r["graph"]["nodes"] == []
    assert r["summary"]["planned_task_invocations"] is None


def test_parameter_shadows_task():
    assert not check(BASE.replace("run()", "run(clean)") + " clean()")["graph"]["nodes"]


def test_unicode_column_and_map():
    r = check(BASE + " 文 = 1; clean.map([])")
    (node,) = r["graph"]["nodes"]
    assert node["location"] == {"line": 6, "column": 9}
    assert node["expansion"] == {"strategy": "map", "cardinality": 0}
    assert r["status"] == "complete"


def test_ironflow_references():
    source = """from prefect_compat import flow, gate, deployment_ref, task
@task(name='same')
def act(): pass
@flow
def run():
    g=gate(name='same')
    g.submit()
    deployment_ref('same').submit()
    act()
"""
    r = check(source, framework="ironflow")
    assert [(n["kind"], n["name"]) for n in r["graph"]["nodes"]] == [
        ("barrier", "same"),
        ("workflow", "same"),
        ("task", "same"),
    ]
    assert "OPAQUE_WORKFLOW" in codes(r)
    assert check(source)["status"] == "error"
    assert codes(check(source, framework="other")) == {"UNSUPPORTED_FRAMEWORK"}


@pytest.mark.parametrize(
    "field", ["max_source_bytes", "max_ast_nodes", "max_ast_depth", "max_graph_nodes"]
)
def test_budgets(field):
    r = check(BASE + " clean()", limits=AnalysisLimits(**{field: 0}))
    assert codes(r) == {"ANALYSIS_LIMIT_EXCEEDED"} and r["graph"] is None


def test_isolated_deterministic_script(tmp_path):
    path = tmp_path / "marker"
    source = (
        f"open({str(path)!r},'w')\nimport absent_module\nraise Exception()\n"
        + BASE
        + " x=clean.submit(); clean.submit(x, wait_for=[x])"
    )
    program = """import sys
sys.path.insert(0,sys.argv[1])
from dagprism import analyze_flow_source
from dagprism.contracts.analysis import dumps
print(dumps(analyze_flow_source(sys.argv[2])))
assert not {'prefect','prefect_compat','ironflow_engine'} & sys.modules.keys()
"""
    outputs = [
        subprocess.check_output(
            [
                sys.executable,
                "-S",
                "-c",
                program,
                str(Path(__file__).resolve().parents[1] / "src"),
                source,
            ],
            cwd=tmp_path,
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        for seed in ("1", "2")
    ]
    assert outputs[0] == outputs[1] and not path.exists()
    assert json.loads(outputs[0])["summary"]["planned_task_invocations"] == 2
    assert json.loads(outputs[0])["summary"]["edge_count"] == 2


def test_two_wrappers_and_opaque_subflow():
    r = check(
        """from prefect import flow,task
def f(): pass
a=task(name='same')(f)
b=task(name='same')(f)
@flow
def child(): pass
@flow()
def parent():
 a()
 b.submit()
 child()
 child()
""",
        entrypoint="parent",
    )
    a, b, c, d = r["graph"]["nodes"]
    assert a["definition_id"] != b["definition_id"]
    assert c["definition_id"] == d["definition_id"]
    assert r["summary"]["planned_task_invocations"] is None


def test_config_expression_cannot_hide_call():
    r = check(BASE + " wrapped=task(name=clean())(clean)")
    assert r["status"] == "partial"


def test_async_call_may_be_unawaited():
    r = check(BASE.replace("def clean", "async def clean") + " clean()")
    assert r["graph"]["nodes"][0]["invocation"] == "unknown"
    assert r["summary"]["planned_task_invocations"] is None


def test_early_exit_affects_reachability():
    r = check(BASE + " if flag: return\n clean()")
    assert r["graph"]["nodes"][0]["reachability"] == "unknown"


def test_main_guard_cannot_select_later_redefinition():
    r = check(MULTI + 'if __name__ == "__main__":\n run()\n@flow\ndef run(): pass')
    assert "AMBIGUOUS_ENTRYPOINT" in codes(r)


def test_module_walrus_invalidates_alias():
    r = check(BASE + " clean()\nx = (clean := replacement)")
    assert r["graph"]["nodes"] == []


def test_dynamic_module_binding():
    r = check(
        "import prefect as pf\npf.task = foreign\n@pf.task\ndef f(): pass\n@pf.flow\ndef run(): f()"
    )
    assert r["status"] != "complete"


def test_annotation_and_return():
    r = check(BASE + " alias: object = clean\n return alias()\n clean()")
    assert r["summary"]["planned_task_invocations"] == 1


def test_utf8_size_boundary():
    src = BASE + " clean() # 文"
    assert (
        check(src, limits=AnalysisLimits(max_source_bytes=len(src)))["status"]
        == "error"
    )
    assert (
        check(src, limits=AnalysisLimits(max_source_bytes=len(src.encode())))["status"]
        == "complete"
    )


def test_factory_arguments_are_evaluated_first():
    r = check("def fn(): pass\n" + BASE + " x=task(retries=clean())(fn); x()")
    assert [n["name"] for n in r["graph"]["nodes"]] == ["wash", "fn"]


def test_deployment_requires_submit():
    r = check(
        "from prefect_compat import flow, deployment_ref\n@flow\ndef run(): deployment_ref('job')()",
        framework="ironflow",
    )
    assert "UNSUPPORTED_INVOCATION" in codes(r)


@pytest.mark.parametrize("opts", ["name=NAME", "**options"])
def test_dynamic_display_name_does_not_select_wrong_flow(opts):
    src = (
        MULTI.replace("@flow\ndef other", f"@flow({opts})\ndef other")
        + 'if __name__ == "__main__":\n other()'
    )
    assert "UNRESOLVED_FLOW_NAME" in codes(check(src))
    assert check(src, entrypoint="run")["graph"]["name"] == "Example"


def test_single_wait_for_is_not_resolved():
    r = check(BASE.replace("run()", "run(future)") + " clean.submit(wait_for=[future])")
    assert r["completeness"]["dependencies"] == "partial"


@pytest.mark.parametrize("body", ["yield 1", "yield from [1]", "if False: yield 1"])
@pytest.mark.parametrize("kind", ["task", "flow"])
def test_generator_call_does_not_claim_blocking_or_count(body, kind):
    report = check(
        f"""from prefect import flow, task
@{kind}
def stream():
    {body}
@task
def finish(): pass
@flow
def run():
    stream()
    finish.submit()
""",
        entrypoint="run",
    )
    assert report["status"] == "partial"
    assert "GENERATOR_INVOCATION" in codes(report)
    assert report["graph"]["nodes"][0]["invocation"] == "unknown"
    assert not report["graph"]["edges"]
    assert report["summary"]["planned_task_invocations"] is None


def test_async_generator_and_nested_scope():
    asynchronous = check(
        BASE.replace("def clean(x=1): return x", "async def clean(): yield 1")
        + " clean()"
    )
    assert "GENERATOR_INVOCATION" in codes(asynchronous)
    for nested in [
        "def inner(): yield 1",
        "f = lambda: (yield 1)",
        "return (i for i in range(2))",
    ]:
        normal = check(BASE.replace(" return x", "\n    " + nested) + " clean()")
        assert normal["status"] == "complete"
        assert normal["graph"]["nodes"][0]["invocation"] == "blocking"


@pytest.mark.skipif(sys.version_info >= (3, 14), reason="Deferred annotations")
def test_yield_in_nested_return_annotation_belongs_to_outer_function():
    report = check(
        BASE.replace(" return x", "\n    def inner() -> (yield 1): pass") + " clean()"
    )
    assert "GENERATOR_INVOCATION" in codes(report)
