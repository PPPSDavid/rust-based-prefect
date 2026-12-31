"""Source tree checks for standalone package boundaries."""

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_license_and_runtime_dependencies():
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert metadata["dependencies"] == []
    assert metadata["license"] == "Apache-2.0"
    assert metadata["license-files"] == ["LICENSE"]
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "Apache License" in license_text and "Version 2.0" in license_text
    if (ROOT.parent / "rust-engine" / "Cargo.toml").exists():
        assert license_text == (ROOT.parent / "LICENSE").read_text(encoding="utf-8")


def test_analysis_does_not_load_runtime_compiler():
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            """
import sys
sys.path.insert(0, sys.argv[1])
import dagprism
assert dagprism.analyze_flow_source('from prefect import flow\\n@flow\\ndef f(): pass')['status'] == 'complete'
assert 'dagprism.planner' not in sys.modules
from dagprism import compile_and_forecast, compile_flow_source
from dagprism import planner
assert compile_and_forecast is planner.compile_and_forecast
assert compile_flow_source is planner.compile_flow_source
""",
            str(ROOT / "src"),
        ],
        check=True,
    )
