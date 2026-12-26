import json
import subprocess
import sys
from pathlib import Path

from scripts import benchmark, test


def test_locked_release_build(tmp_path, monkeypatch):
    library = tmp_path / "libironflow_engine.so"
    library.touch()

    def build(args, **kwargs):
        assert "--locked" in args and "--release" in args
        assert kwargs["check"]
        event = {
            "reason": "compiler-artifact",
            "target": {"name": "ironflow_engine", "crate_types": ["cdylib"]},
            "filenames": [str(library)],
        }
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(event))

    monkeypatch.setattr(subprocess, "run", build)
    assert test.build_engine(release=True) == library


def test_runner_isolates_imports_and_inherited_settings(tmp_path, monkeypatch):
    library = tmp_path / "release.so"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IRONFLOW_DATABASE_URL", "postgres://unexpected")
    monkeypatch.setenv("IRONFLOW_USE_RUST_FSM", "0")
    monkeypatch.setenv("IRONFLOW_HISTORY_PATH", "unexpected")
    monkeypatch.setattr(
        sys, "argv", ["benchmark.py", "run", "--out-json", "result.json"]
    )

    def build(*, release):
        assert release
        return library

    monkeypatch.setattr(benchmark, "build_engine", build)

    def run(args, *, cwd, env):
        assert Path(cwd) != tmp_path
        assert env["IRONFLOW_RUST_LIB"] == str(library)
        assert env["IRONFLOW_USE_RUST_FSM"] == "1"
        assert not env.get("IRONFLOW_DATABASE_URL")
        assert "IRONFLOW_HISTORY_PATH" not in env
        assert env["IRONFLOW_BENCHMARK_CWD"] == str(tmp_path)
        return subprocess.CompletedProcess(args, 3)

    monkeypatch.setattr(subprocess, "run", run)
    assert benchmark.main() == 3
