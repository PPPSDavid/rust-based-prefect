"""Run only fixed local probes in an isolated temporary Prefect server."""

import json
import time
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from typing import Any

from benchmarks.dagprism.cases import CASES, PREFECT_VERSION
from benchmarks.dagprism.records import normalize


def completed(client: Any, flows: dict[Any, str]) -> dict[str, list[Any]]:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        grouped: dict[str, list[Any]] = {case: [] for case in CASES}
        for run in client.read_task_runs(limit=100):
            grouped[flows[run.flow_run_id]].append(run)
        if all(
            len(grouped[name]) == case.runs
            and all(run.state and run.state.is_completed() for run in grouped[name])
            for name, case in CASES.items()
        ):
            return grouped
        time.sleep(0.25)
    raise RuntimeError(
        f"Incomplete Prefect records: {[(k, len(v)) for k, v in grouped.items()]}"
    )


def main() -> None:
    if version("prefect") != PREFECT_VERSION:
        raise RuntimeError(f"Expected prefect=={PREFECT_VERSION}")
    harness = import_module("prefect.testing.utilities").prefect_test_harness
    get_client = import_module("prefect.client.orchestration").get_client
    with harness(server_startup_timeout=150):
        from benchmarks.dagprism import flows

        tasks = (flows.step, flows.other, flows.combine, flows.records)
        keys = {task.task_key: task.fn.__name__ for task in tasks}
        if len(keys) != len(tasks):
            raise ValueError("Ambiguous Prefect task keys")
        ids = {}
        for name, case in CASES.items():
            state = getattr(flows, case.flow)(*case.args, return_state=True)
            if not state.is_completed() or not state.state_details.flow_run_id:
                raise RuntimeError(f"{name} failed: {state}")
            ids[state.state_details.flow_run_id] = name
        with get_client(sync_client=True) as client:
            observed = completed(client, ids)
        rows = {name: normalize(runs, keys) for name, runs in observed.items()}
    Path("observed.json").write_text(json.dumps(rows, sort_keys=True))


if __name__ == "__main__":
    main()
