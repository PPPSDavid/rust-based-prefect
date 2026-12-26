"""Regression tests for the checkout test command."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts import test as runner


def test_build_uses_cargo_artifact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    library = tmp_path / "libironflow_engine.dylib"
    library.touch()
    message = {
        "reason": "compiler-artifact",
        "target": {"name": "ironflow_engine", "crate_types": ["rlib", "cdylib"]},
        "filenames": ["libironflow_engine.rlib", str(library)],
    }

    def build(args, **kwargs):
        assert "--locked" in args
        assert kwargs["check"]
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(message))

    monkeypatch.setattr(subprocess, "run", build)
    assert runner.build_engine() == library
    library.unlink()
    with pytest.raises(RuntimeError, match="cdylib"):
        runner.build_engine()


def test_inherited_overrides_are_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("IRONFLOW_RUST_LIB", "stale.so")
    monkeypatch.setenv("PYTHONPATH", "other_checkout")
    library = tmp_path / "ironflow_engine.dll"
    env = runner.test_environment(library)
    assert env["IRONFLOW_RUST_LIB"] == str(library)
    assert env["PYTHONPATH"].split(os.pathsep) == [
        str(runner.ROOT / "python-shim/src"),
        str(runner.ROOT / "static-planner/src"),
        str(runner.ROOT),
    ]
