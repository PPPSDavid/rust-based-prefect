"""Run pytest against the Python sources and Cargo artifact from this checkout."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITES = "python-shim/tests static-planner/tests benchmarks/tests scripts/tests"


def build_engine(*, release: bool = False) -> Path:
    # Cargo reports the actual output even with a custom target directory or triple.
    build = subprocess.run(
        [
            "cargo",
            "build",
            "--locked",
            *(["--release"] if release else []),
            "--lib",
            "--message-format=json-render-diagnostics",
        ],
        cwd=ROOT / "rust-engine",
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    for line in build.stdout.splitlines():
        event = json.loads(line)
        if event["reason"] != "compiler-artifact":
            continue
        target = event["target"]
        if target["name"] != "ironflow_engine" or "cdylib" not in target["crate_types"]:
            continue
        for name in event["filenames"]:
            path = Path(name)
            if path.suffix in {".so", ".dll", ".dylib"} and path.is_file():
                return path
    raise RuntimeError("Cargo did not produce an ironflow_engine cdylib")


def test_environment(library: Path) -> dict[str, str]:
    sources = [ROOT / "python-shim/src", ROOT / "static-planner/src", ROOT]
    return {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(map(str, sources)),
        "IRONFLOW_RUST_LIB": str(library),
    }


def main() -> int:
    try:
        env = test_environment(build_engine())
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except (OSError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1

    # Exercise symbol binding even for selections that skip native tests.
    probe = "from prefect_compat.rust_bridge import load_ironflow_library; load_ironflow_library()"
    result = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=env)
    if result.returncode:
        return result.returncode
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-o", f"testpaths={SUITES}", *sys.argv[1:]],
        cwd=ROOT,
        env=env,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
