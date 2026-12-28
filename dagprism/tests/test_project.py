"""M01–M22: resolve only the Python symbols needed for the selected workflow."""

import json
from importlib.resources import files

import pytest
from jsonschema import Draft202012Validator

from dagprism import (
    AnalysisLimits,
    analyze_flow_project,
    analyze_flow_source,
    analyze_flow_sources,
)

SCHEMA = Draft202012Validator(
    json.loads(
        files("dagprism").joinpath("contracts", "analysis-0.1.schema.json").read_text()
    )
)
TASK = """from prefect import task
@task
def clean(x): return x
"""
ENTRY = "flows/run.py"


def project(imports, body, extra=None):
    return {
        "flows/__init__.py": "",
        ENTRY: f"""from prefect import flow
{imports}
@flow
def pipeline():
    {body}
""",
        "jobs/__init__.py": "from .tasks import clean",
        "jobs/tasks.py": TASK,
        **(extra or {}),
    }


def analyze(sources, **kw):
    r = analyze_flow_sources(sources, entry_file=ENTRY, **kw)
    SCHEMA.validate(r)
    return r


def codes(r):
    return {d["code"] for d in r["diagnostics"]}


@pytest.mark.parametrize(
    "imports,call",
    [
        ("from jobs.tasks import clean", "clean"),
        ("from jobs.tasks import clean as normalize", "normalize"),
        ("import jobs.tasks as j", "j.clean"),
        ("import jobs.tasks", "jobs.tasks.clean"),
        ("from jobs import tasks", "tasks.clean"),
        ("from jobs import clean", "clean"),
        ("from .local import clean", "clean"),
    ],
)
def test_m01_to_m05_import_forms(imports, call):
    r = analyze(project(imports, f"{call}.submit(1)", {"flows/local.py": TASK}))
    assert r["status"] == "complete"
    assert r["graph"]["definitions"][0]["location"]["file"] == (
        "flows/local.py" if ".local" in imports else "jobs/tasks.py"
    )
    assert r["graph"]["nodes"][0]["location"]["file"] == ENTRY


@pytest.mark.parametrize(
    "imports,code",
    [
        ("from a import fn", "CIRCULAR_IMPORT"),
        ("from missing import fn", "UNRESOLVED_IMPORT"),
        ("from invalid import fn", "SYNTAX_ERROR"),
        ("from ..outside import fn", "UNSAFE_SOURCE_PATH"),
    ],
)
def test_m06_m07_partial(imports, code):
    r = analyze(
        project(
            f"{imports}\nfrom jobs import clean",
            "fn(); clean(1)",
            {
                "a.py": "from b import fn",
                "b.py": "from a import fn",
                "invalid.py": "def bad(",
            },
        )
    )
    assert r["status"] == "partial"
    assert code in codes(r)
    assert len(r["graph"]["nodes"]) == 1
    assert r["summary"]["planned_task_invocations"] is None


def test_m08_dynamic_no_execution(tmp_path):
    marker = tmp_path / "ran"
    source = f"open({str(marker)!r}, 'w')\n" + TASK
    r = analyze(
        project(
            "from mod import clean",
            "clean(1); __import__('mod').clean(2)",
            {"mod.py": source},
        )
    )
    assert r["status"] == "partial"
    assert len(r["graph"]["nodes"]) == 1
    assert not marker.exists()


def test_m09_m10_same_names_and_reexports():
    r = analyze(
        project(
            "from jobs import clean\nfrom jobs.tasks import clean as alias\nfrom other import clean as second",
            "alias(0); clean(1); second(2)",
            {"other.py": TASK},
        )
    )
    a, b, c = r["graph"]["nodes"]
    assert a["definition_id"] == b["definition_id"] != c["definition_id"]
    assert r["summary"]["resolved_task_definitions"] == 2


@pytest.mark.parametrize("framework", ["prefect", "ironflow"])
def test_m11_m12_m13_nested_helpers(framework):
    sources = project(
        "from outer import stage\nfrom jobs import clean",
        "a=stage([1,2]); clean.map(a)",
        {
            "outer.py": "from jobs.inner import inner\ndef stage(x): return inner(x)",
            "jobs/inner.py": "from .tasks import clean\ndef inner(x): return clean.map(x)",
        },
    )
    if framework == "ironflow":
        sources = {
            k: v.replace("prefect", "prefect_compat") for k, v in sources.items()
        }
    r = analyze(sources, framework=framework)
    assert r["status"] == "complete"
    assert r["summary"]["planned_task_invocations"] == 4
    node = r["graph"]["nodes"][0]
    assert node["location"]["file"] == "jobs/inner.py"
    assert [loc["file"] for loc in node["extensions"]["python"]["call_path"]] == [
        ENTRY,
        "outer.py",
    ]
    (edge,) = r["graph"]["edges"]
    assert edge["binding"] == "pairwise" and edge["location"]["file"] == ENTRY


def test_m14_m15_m16_m17_local_shadow_and_unused_import():
    sources = project(
        "from jobs import clean\nfrom other import plain\nimport broken",
        "clean=plain; clean(1)",
        {
            "broken.py": "def syntax(",
            "other.py": "from prefect import flow\n@flow\ndef other(): pass\ndef plain(x): return x",
        },
    )
    r = analyze(sources)
    assert r["status"] == "complete" and not r["graph"]["nodes"]


def test_m18_star():
    r = analyze(project("from jobs import *\nfrom prefect import flow", "clean(1)"))
    assert "WILDCARD_IMPORT" in codes(r) and r["status"] == "partial"


@pytest.mark.parametrize(
    "entry", ["../main.py", "/tmp/main.py", "C:/main.py", "..\\main.py", ".env"]
)
def test_m19_entry(entry, tmp_path):
    r = analyze_flow_project(tmp_path, entry_file=entry)
    SCHEMA.validate(r)
    assert "UNSAFE_SOURCE_PATH" in codes(r)
    assert entry not in json.dumps(r)


def test_m20_symlink(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (tmp_path / "outside.py").write_text(TASK)
    (root / "main.py").write_text(
        project("from escape import clean", "clean(1)")[ENTRY]
    )
    try:
        (root / "escape.py").symlink_to(tmp_path / "outside.py")
    except OSError:
        pytest.skip()
    r = analyze_flow_project(root, entry_file="main.py")
    assert "UNSAFE_SOURCE_PATH" in codes(r)
    assert not r["graph"]["nodes"]


@pytest.mark.parametrize(
    "limit",
    [
        {"max_modules": 1},
        {"max_import_depth": 1},
        {"max_total_source_bytes": 100},
        {"max_ast_nodes": 24},
    ],
)
def test_m21_limits(limit):
    r = analyze(
        project("from jobs import clean", "clean(1)"), limits=AnalysisLimits(**limit)
    )
    assert r["status"] == "error" and "ANALYSIS_LIMIT_EXCEEDED" in codes(r)


def test_m22_cache_and_determinism(tmp_path, monkeypatch):
    sources = project(
        "from jobs import clean\nfrom jobs.tasks import clean as alias",
        "clean(1); alias(2)",
    )
    from dagprism.adapters.providers import InMemorySourceProvider

    reads = []
    original = InMemorySourceProvider.read_source

    def read(self, path, max_bytes):
        reads.append(path)
        return original(self, path, max_bytes)

    monkeypatch.setattr(InMemorySourceProvider, "read_source", read)
    r = analyze(sources)
    assert reads.count("jobs/tasks.py") == 1
    assert r == analyze(dict(reversed(sources.items())))
    for directory in ("one", "two"):
        root = tmp_path / directory
        for path, text in sources.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text)
        assert r == analyze_flow_project(root, entry_file=ENTRY)
        assert "UNRESOLVED_IMPORT" in codes(
            analyze_flow_source(sources[ENTRY], filename=str(root / ENTRY))
        )


def test_module_attribute_requires_import_evidence():
    r = analyze(project("import jobs", "jobs.tasks.clean(1)", {"jobs/__init__.py": ""}))
    assert r["status"] == "partial" and not r["graph"]["nodes"]


def test_no_implicit_builtin_export():
    r = analyze(
        project(
            "from mod import range\nfrom jobs import clean",
            "clean.map(range(3))",
            {"mod.py": ""},
        )
    )
    assert r["status"] == "partial" and "UNRESOLVED_IMPORT" in codes(r)


def test_relative_import_requires_package():
    r = analyze(
        project("from .tasks import clean", "clean(1)", {"flows/tasks.py": TASK})
        | {"flows/__init__.py": ""}
    )
    assert r["status"] == "complete"


def test_imported_helper_errors_use_defining_file():
    r = analyze(
        project(
            "from stage import process",
            "process()",
            {"stage.py": "def process():\n from missing import x\n return x()"},
        )
    )
    assert r["status"] == "partial"
    assert all(d["location"]["file"] == "stage.py" for d in r["diagnostics"])


def test_local_framework_shadow_is_not_a_framework():
    r = analyze(
        project(
            "from jobs import clean",
            "clean(1)",
            {"prefect.py": "def task(fn): return fn\ndef flow(fn): return fn"},
        )
    )
    assert r["status"] == "error" and "SHADOWED_FRAMEWORK" in codes(r)


def test_unrelated_import_and_alias_are_lazy():
    r = analyze(
        project("import huge\nunused=huge", "pass", {"huge.py": "#" * 1024}),
        limits=AnalysisLimits(max_source_bytes=200),
    )
    assert r["status"] == "complete"


def test_cross_file_transitive_data_and_precedence():
    r = analyze(
        project(
            "from jobs import clean\nfrom stage import process",
            "first=clean.submit(1); process(first)",
            {
                "stage.py": "from jobs import clean\ndef process(x): return clean.submit(x, wait_for=[x])"
            },
        )
    )
    assert r["status"] == "complete"
    assert {e["kind"] for e in r["graph"]["edges"]} == {"data", "precedence"}
    assert all(e["location"]["file"] == "stage.py" for e in r["graph"]["edges"])


def test_write_to_project_module_through_alias():
    r = analyze(
        project(
            "import jobs.tasks as t\nother=t\nother.clean=lambda: None", "t.clean(1)"
        )
    )
    assert r["status"] == "partial" and not r["graph"]["nodes"]


@pytest.mark.parametrize("body", ["noop(); stage()", "stage(); noop()"])
def test_depth_limit_independent_of_import_cache(body):
    r = analyze(
        project(
            "from a import stage\nfrom b import noop",
            body,
            {
                "a.py": "from b import helper\ndef stage(): helper()",
                "b.py": "from c import clean\ndef helper(): clean(1)\ndef noop(): pass",
                "c.py": TASK,
            },
        ),
        limits=AnalysisLimits(max_import_depth=2),
    )
    assert "ANALYSIS_LIMIT_EXCEEDED" in codes(r)


def test_package_alias():
    r = analyze(
        project(
            "from jobs import clean",
            "clean(1)",
            {"jobs/__init__.py": "from .tasks import clean as work\nclean=work"},
        )
    )
    assert r["status"] == "complete"


def test_syntax_failure_charged_against_module_limit():
    r = analyze(
        project("import a,b", "a.f(); b.f()", {"a.py": "def bad(", "b.py": "def bad("}),
        limits=AnalysisLimits(max_modules=2),
    )
    assert "ANALYSIS_LIMIT_EXCEEDED" in codes(r)


def test_package_explicit_submodule_reexport():
    r = analyze(
        project(
            "from jobs import tasks",
            "tasks.clean(1)",
            {"jobs/__init__.py": "from . import tasks"},
        )
    )
    assert r["status"] == "complete"


def test_wildcard_shadowing_entry_decorator():
    r = analyze(project("from jobs import *", "clean(1)"))
    assert "WILDCARD_IMPORT" in codes(r)
    assert r["status"] != "complete"


def test_project_single_file_entry_error_and_shadow():
    r = analyze_flow_sources({}, entry_file=ENTRY)
    assert r["status"] == "error" and r["graph"] is None
    r = analyze(
        project(
            "from jobs import clean",
            "clean(1)",
            {
                "jobs/tasks.py": "from prefect import task\n@task\ndef clean(x): return x\n"
            },
        ),
        entrypoint="clean",
    )
    assert "ENTRYPOINT_NOT_FOUND" in codes(r)
