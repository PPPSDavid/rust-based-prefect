"""Build both archives and exercise the standalone install outside the checkout."""

import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def check(directory: Path) -> None:
    # uv builds a wheel from the sdist, catching omissions from either artifact.
    subprocess.run(["uv", "build", str(ROOT), "--out-dir", str(directory)], check=True)
    (wheel,) = directory.glob("dagprism-*.whl")
    (sdist,) = directory.glob("dagprism-*.tar.gz")
    with tarfile.open(sdist) as archive:
        assert any(n.endswith("/LICENSE") for n in archive.getnames())
    env = directory / "env"
    subprocess.run(["uv", "venv", "--python", sys.executable, str(env)], check=True)
    bin_dir = env / ("Scripts" if os.name == "nt" else "bin")
    python = bin_dir / ("python.exe" if os.name == "nt" else "python")
    subprocess.run(
        ["uv", "pip", "install", "--no-deps", "--python", str(python), str(wheel)],
        check=True,
    )
    subprocess.run(
        [
            python,
            "-I",
            "-c",
            """
from importlib.metadata import distribution
import sys
dist = distribution("dagprism")
assert not dist.requires
assert dist.metadata["License-Expression"] == "Apache-2.0"
assert any(p.name == "LICENSE" and "Apache License" in p.read_text() for p in dist.files)
assert any(p.name == "analysis-0.1.schema.json" for p in dist.files)
import dagprism
assert "dagprism.planner" not in sys.modules
assert dagprism.compile_and_forecast("a.submit()", "demo")["forecast"]["task_count"] == 1
""",
        ],
        cwd=directory,
        check=True,
    )
    command = bin_dir / ("dagprism.exe" if os.name == "nt" else "dagprism")
    args = ["analyze", "-", "--format", "json"]
    source = b"from prefect import flow, task\n@task\ndef a(): pass\n@flow\ndef f(): a.submit()"
    options = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    cli = subprocess.check_output(
        [command, *args], input=source, cwd=directory, env=options
    )
    module = subprocess.check_output(
        [python, "-I", "-m", "dagprism", *args], input=source, cwd=directory
    )
    assert cli == module
    assert json.loads(cli)["summary"]["planned_task_invocations"] == 1


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
    print("Standalone package checks passed.")
