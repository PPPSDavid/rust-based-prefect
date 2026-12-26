"""Compare completed local flows in separate Python environments on one host."""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WORKERS = 8
CASES = (("map", 500), ("chain", 100))


def engine_order(index: int) -> tuple[str, str]:
    return ("prefect", "ironflow") if index % 2 else ("ironflow", "prefect")


def validate(shape: str, size: int, result: int, inputs: list[int]) -> None:
    expected = size if shape == "chain" else size * (size + 1) // 2
    if result != expected or sorted(inputs) != list(range(size)):
        raise ValueError(
            f"{shape} expected {size} tasks and {expected}, got {len(inputs)} and {result}"
        )


def worker_env(home: Path) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("PREFECT_", "IRONFLOW_", "PYTHON", "VIRTUAL_ENV"))
    }
    env.update(
        PREFECT_HOME=str(home),
        PREFECT_SERVER_ANALYTICS_ENABLED="false",
        PREFECT_LOGGING_LEVEL="WARNING",
        NO_PROXY="localhost,127.0.0.1",
        PYTHONHASHSEED="0",
        PYTHONNOUSERSITE="1",
    )
    return env


def measure(
    api: Any, runner: Any, shape: str, size: int, prior_tasks: int
) -> dict[str, Any]:
    inputs: list[int] = []

    @api.task
    def increment(x: int) -> int:
        inputs.append(x)
        return x + 1

    @api.flow(task_runner=runner(max_workers=WORKERS))
    def workload(n: int) -> int:
        if shape == "map":
            return sum(f.result() for f in increment.map(range(n)))
        previous = increment.submit(0)
        for _ in range(1, n):
            previous = increment.submit(previous, wait_for=[previous])
        return previous.result()

    validate(shape, 5, workload(5), inputs)
    if api.__name__ == "prefect":
        wait_for_prefect_records(prior_tasks + 5)
    inputs.clear()
    start = time.perf_counter()
    result = workload(size)
    seconds = time.perf_counter() - start
    validate(shape, size, result, inputs)
    return dict(shape=shape, tasks=len(inputs), result=result, seconds=seconds)


def wait_for_prefect_records(count: int) -> None:
    # Task events are sent asynchronously. Verify the isolated server has
    # recorded every task before teardown, outside the flow-return timer.
    get_client = import_module("prefect.client.orchestration").get_client
    deadline = time.monotonic() + 60
    with get_client(sync_client=True) as client:
        while time.monotonic() < deadline:
            tasks = {
                task.id: task
                for offset in range(0, count + 1, 100)
                for task in client.read_task_runs(offset=offset, limit=100)
            }
            if len(tasks) == count and all(
                t.state and t.state.is_completed() for t in tasks.values()
            ):
                return
            time.sleep(0.5)
    raise RuntimeError(f"Expected {count} completed tasks in Prefect")


def worker(engine: str, index: int) -> None:
    with ExitStack() as stack:
        if engine == "prefect":
            api = import_module("prefect")
            version = api.__version__
            runner = import_module("prefect.task_runners").ThreadPoolTaskRunner
            harness = import_module("prefect.testing.utilities").prefect_test_harness
            stack.enter_context(harness(server_startup_timeout=90))
        else:
            from prefect_compat.task_runners import ThreadPoolTaskRunner

            from benchmarks.native_matrix import benchmark_plane, close_plane

            api = import_module("prefect_compat")
            runner = ThreadPoolTaskRunner
            version = (ROOT / "VERSION").read_text().strip()
            plane = benchmark_plane("sample.jsonl")
            stack.callback(close_plane, plane)
            api.set_control_plane(plane)

        cases = CASES[::-1] if index % 2 else CASES
        count = 0
        rows = []
        for shape, size in cases:
            rows.append(measure(api, runner, shape, size, count))
            count += size + 5
        if engine == "prefect":
            wait_for_prefect_records(count)
        elif len(plane._tasks) != count or any(
            t.state.value != "COMPLETED" for t in plane._tasks.values()
        ):
            raise RuntimeError(f"Expected {count} completed tasks in IronFlow")
        Path("results.json").write_text(
            json.dumps(
                {
                    "engine": engine,
                    "version": version,
                    "pair": index + 1,
                    "python": platform.python_version(),
                    "samples": rows,
                    "completed_including_warmups": count,
                }
            )
        )


def run_pair(index: int, prefect_python: Path, library: Path) -> list[dict[str, Any]]:
    pair = []
    for engine in engine_order(index):
        with tempfile.TemporaryDirectory() as tmp:
            env = worker_env(Path(tmp))
            python = prefect_python
            if engine == "ironflow":
                python = Path(sys.executable)
                env.update(
                    IRONFLOW_BENCHMARK_RELEASE=str(library),
                    IRONFLOW_RUST_LIB=str(library),
                    IRONFLOW_USE_RUST_FSM="1",
                    PYTHONPATH=os.pathsep.join(
                        map(str, (ROOT, ROOT / "python-shim/src"))
                    ),
                )
            subprocess.run(
                [
                    python,
                    Path(__file__).resolve(),
                    "--worker",
                    engine,
                    "--index",
                    str(index),
                ],
                check=True,
                cwd=tmp,
                env=env,
                timeout=600,
            )
            row = json.loads((Path(tmp) / "results.json").read_text())
            if row["python"] != platform.python_version():
                raise ValueError("Both engines require the same Python version")
            print(row, flush=True)
            pair.append(row)
    return pair


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefect-python", type=Path)
    parser.add_argument("--pairs", type=int, default=6)
    parser.add_argument("--out", type=Path, default=ROOT / "docs/perf_comparison.json")
    parser.add_argument("--worker", choices=engine_order(0), help=argparse.SUPPRESS)
    parser.add_argument("--index", type=int, default=0, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.index)
        return
    if not args.prefect_python or args.pairs < 1:
        parser.error("Supply --prefect-python and a positive pair count")
    sys.path.insert(0, str(ROOT))
    from scripts.test import build_engine

    library = build_engine(release=True)
    sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    rust = subprocess.check_output(
        ["rustc", "--version"], cwd=ROOT / "rust-engine", text=True
    ).strip()
    rows = []
    for i in range(args.pairs):
        rows.extend(run_pair(i, args.prefect_python.absolute(), library))
    for row in rows:
        row.update(
            git_sha=sha,
            ironflow_rustc=rust,
            workers=WORKERS,
            os=platform.platform(),
            database="sqlite",
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rows, indent=2) + "\n")
    for shape, _ in CASES:
        for engine in engine_order(0):
            values = [
                s["seconds"]
                for row in rows
                if row["engine"] == engine
                for s in row["samples"]
                if s["shape"] == shape
            ]
            print(shape, engine, "median seconds", statistics.median(values))


if __name__ == "__main__":
    main()
