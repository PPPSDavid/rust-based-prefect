"""Exercise the module entry point outside the checkout."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from dagprism.contracts.analysis import dumps

from dagprism import AnalysisLimits, analyze_flow_project, analyze_flow_source

FLOW = """from prefect import flow, task
@task
def clean(x): return x
@flow
def pipeline():
    first = clean.submit(1)
    return clean.submit(first)
"""
JSON = ("--format", "json")


def run(root, *args, source=b""):
    src = Path(__file__).resolve().parents[1] / "src"
    return subprocess.run(
        [sys.executable, "-P", "-m", "dagprism", "analyze", *args],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(src)},
        input=source,
        capture_output=True,
        timeout=15,
    )


def test_file_json_matches_api_and_never_runs(tmp_path):
    source = FLOW + "\nopen('ran', 'w').close()"
    path = tmp_path / "flow.py"
    path.write_bytes(source.encode())
    proc = run(tmp_path, str(path), *JSON)
    assert proc.returncode == 0 and proc.stderr == b""
    assert not (tmp_path / "ran").exists()
    expected = analyze_flow_source(source, filename="flow.py")
    assert proc.stdout == (dumps(expected) + "\n").encode()


def test_text_distinguishes_sites_and_edges(tmp_path):
    proc = run(tmp_path, "-", source=FLOW.encode())
    assert proc.returncode == 0
    text = proc.stdout.decode()
    assert "pipeline" in text and "complete" in text
    assert "n1 clean" in text and "n2 clean" in text
    assert "n1 -> n2" in text and "data" in text and "direct" in text


def test_partial_strict_changes_only_exit_code(tmp_path):
    source = (
        FLOW.replace("pipeline()", "pipeline(xs)")
        .replace("clean.submit(1)", "clean.map(xs)")
        .encode()
    )
    normal = run(tmp_path, "-", *JSON, source=source)
    strict = run(tmp_path, "-", *JSON, "--strict", source=source)
    assert (normal.returncode, strict.returncode) == (0, 1)
    assert strict.stdout == normal.stdout
    assert json.loads(normal.stdout)["status"] == "partial"
    text = run(tmp_path, "-", source=source).stdout
    assert b"unknown" in text and b"UNKNOWN_CARDINALITY" in text


def test_entrypoint_and_framework(tmp_path):
    source = (
        FLOW.replace("from prefect ", "from prefect_compat ")
        + "\n@flow\ndef second(): pass"
    )
    args = ("-", "--framework", "ironflow", *JSON)
    error = run(tmp_path, *args, source=source.encode())
    assert error.returncode == 2
    assert json.loads(error.stdout)["diagnostics"][0]["code"] == "AMBIGUOUS_ENTRYPOINT"
    chosen = run(tmp_path, *args, "--entrypoint", "second", source=source.encode())
    assert chosen.returncode == 0
    assert json.loads(chosen.stdout)["summary"]["planned_task_invocations"] == 0


@pytest.mark.skipif(os.open not in os.supports_dir_fd, reason="POSIX project reader")
def test_project_explicit_only(tmp_path):
    root = tmp_path / "src"
    root.mkdir()
    (root / "tasks.py").write_text(
        "from prefect import task\n@task\ndef clean(x): return x"
    )
    source = "from prefect import flow\nfrom tasks import clean\n@flow\ndef f(): return clean(1)"
    (root / "main.py").write_text(source)
    single = run(tmp_path, "src/main.py", *JSON)
    assert json.loads(single.stdout) == analyze_flow_source(source, filename="main.py")
    project = run(tmp_path, "main.py", "--project-root", "src", *JSON)
    assert project.returncode == 0
    assert json.loads(project.stdout) == analyze_flow_project(
        root, entry_file="main.py"
    )
    unsafe = run(tmp_path, "../main.py", "--project-root", "src", *JSON)
    assert unsafe.returncode == 2 and b"UNSAFE_SOURCE_PATH" in unsafe.stdout


@pytest.mark.parametrize(
    "source",
    [b"def (", b"\xff", b"x" * (AnalysisLimits().max_source_bytes + 1)],
    ids=["syntax", "encoding", "size"],
)
def test_invalid_input_is_a_report(tmp_path, source):
    proc = run(tmp_path, "-", *JSON, source=source)
    assert proc.returncode == 2 and not proc.stderr
    assert json.loads(proc.stdout)["status"] == "error"


def test_missing_file_and_usage(tmp_path):
    missing = run(tmp_path, "missing.py", *JSON)
    assert missing.returncode == 2 and b"SOURCE_READ_ERROR" in missing.stdout
    for args in [
        ("-", "--project-root", "."),
        ("-", "--entrypoint", " "),
        ("-", "--format", "bad"),
    ]:
        proc = run(tmp_path, *args)
        assert proc.returncode == 2 and not proc.stdout and b"usage:" in proc.stderr


def test_utf8_bom_preserves_api_semantics(tmp_path):
    source = "\ufeff" + FLOW
    proc = run(tmp_path, "-", *JSON, source=source.encode())
    assert json.loads(proc.stdout) == analyze_flow_source(source)


def test_text_escapes_terminal_controls_and_preserves_unicode(tmp_path):
    source = FLOW.replace("@task", r'@task(name="整理\x1b[31m")').encode()
    text = run(tmp_path, "-", source=source)
    assert text.returncode == 0
    assert "整理" in text.stdout.decode() and b"\x1b" not in text.stdout


def test_closed_stdin_returns_input_error(monkeypatch):
    from dagprism.cli import _read

    monkeypatch.setattr(sys, "stdin", None)
    with pytest.raises(OSError):
        _read("-", 100)


def test_query_matches_sdk_and_retains_strict_exit(tmp_path):
    from dagprism import project_report

    source = FLOW.replace("pipeline()", "pipeline(xs)").replace(
        "clean.submit(1)", "clean.map(xs)"
    )
    report = analyze_flow_source(source)
    for view in ("summary", "graph", "dependencies", "diagnostics"):
        node = "n2" if view == "dependencies" else None
        args = ("--node", node, *JSON) if node else ()
        proc = run(
            tmp_path, "-", "--strict", "--view", view, *args, source=source.encode()
        )
        assert proc.returncode == 1 and not proc.stderr
        expected = project_report(report, view, node=node)
        assert proc.stdout == (dumps(expected) + "\n").encode()


def test_query_errors_and_invalid_selectors(tmp_path):
    failure = run(tmp_path, "-", "--view", "summary", source=b"def (")
    assert failure.returncode == 2 and json.loads(failure.stdout)["status"] == "error"
    for args in [
        ("--node", "n1"),
        ("--view", "graph", "--node", "n1"),
        ("--view", "dependencies"),
        ("--view", "dependencies", "--node", "n999"),
        ("--view", "summary", "--format", "text"),
    ]:
        proc = run(tmp_path, "-", *args, source=FLOW.encode())
        assert proc.returncode == 2 and not proc.stdout and b"usage:" in proc.stderr


@pytest.mark.skipif(os.name != "posix", reason="POSIX surrogateescape arguments")
def test_invalid_node_encoding_is_a_usage_error(tmp_path):
    proc = run(
        tmp_path, "-", "--view", "dependencies", "--node", "\udcff", source=b"def ("
    )
    assert proc.returncode == 2 and not proc.stdout and b"usage:" in proc.stderr
