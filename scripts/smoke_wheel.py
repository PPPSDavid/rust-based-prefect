"""Exercise the installed wheel with python -I /path/to/scripts/smoke_wheel.py."""

import sys
import sysconfig
import tomllib
from contextlib import nullcontext
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory


def check_installation() -> None:
    if not sys.flags.isolated:
        raise RuntimeError("Run this check with python -I")

    project = Path(__file__).resolve().parents[1] / "python-shim" / "pyproject.toml"
    expected = tomllib.loads(project.read_text(encoding="utf-8"))["project"]
    dist = distribution(expected["name"])
    if dist.version != expected["version"]:
        raise RuntimeError(f"Installed {dist.version}, expected {expected['version']}")

    import prefect_compat
    from prefect_compat.rust_bridge import load_ironflow_library

    module = Path(prefect_compat.__file__).resolve()
    roots = {Path(sysconfig.get_path(key)).resolve() for key in ("platlib", "purelib")}
    installed = {Path(entry.locate()).resolve() for entry in dist.files or ()}
    if module.parent.parent not in roots or module not in installed:
        raise RuntimeError(f"Imported prefect_compat outside the wheel: {module}")

    native = Path(load_ironflow_library()._name).resolve()
    if native.parent != module.parent / "native" or native not in installed:
        raise RuntimeError(f"Loaded engine outside the wheel: {native}")
    print(f"{dist.name} {dist.version} loaded from {module} with {native}")


def check_runtime() -> None:
    from prefect_compat import InMemoryControlPlane, flow, set_control_plane, task

    @task
    def increment(value: int) -> int:
        return value + 1

    @task
    def double(value: int) -> int:
        if value < 0:
            raise ValueError("negative input")
        return value * 2

    @flow()
    def calculate(value: int) -> int:
        return double.submit(increment.submit(value)).result()

    # Windows holds SQLite handles until the smoke process exits. The parent
    # verifier owns the temporary working directory and cleans up after exit.
    workspace = nullcontext(sys.argv[1]) if len(sys.argv) == 2 else TemporaryDirectory()
    with workspace as directory:
        history = Path(directory) / "history.jsonl"
        set_control_plane(InMemoryControlPlane(history_path=str(history)))
        result = calculate(20)
        if result != 42:
            raise RuntimeError(f"Expected 42 from dependent task, got {result!r}")
        try:
            calculate(-2)
        except ValueError as exc:
            if str(exc) != "negative input":
                raise
        else:
            raise RuntimeError("Flow did not propagate the task failure")
    print("Dependent task result and failure propagation passed")


if __name__ == "__main__":
    check_installation()
    check_runtime()
