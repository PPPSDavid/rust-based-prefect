"""Force the registration/start race without relying on scheduler timing."""

import multiprocessing as mp
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from prefect_compat.process_workers import (
    ProcessWorkerTerminated,
    TaskProcessRegistry,
    run_in_registered_process,
)


@pytest.mark.airtight
@pytest.mark.parametrize("after_spawn", [False, True])
def test_cancel_during_start(monkeypatch, tmp_path: Path, after_spawn: bool):
    registry = TaskProcessRegistry()
    flow_id, task_id = uuid4(), uuid4()
    marker = tmp_path / "executed"
    starting, resume = Event(), Event()
    process_type = mp.get_context("spawn").Process
    start = process_type.start

    def paused_start(process):
        if after_spawn:
            start(process)
        starting.set()
        assert resume.wait(10)
        if not after_spawn:
            start(process)

    monkeypatch.setattr(process_type, "start", paused_start)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(
            run_in_registered_process,
            flow_run_id=flow_id,
            task_run_id=task_id,
            fn=Path.touch,
            args=(marker,),
            registry=registry,
        )
        try:
            assert starting.wait(10)
            (worker,) = registry.snapshot_for_flow(flow_id)
            assert (worker.process.pid is not None) == after_spawn
            targeted = registry.terminate_flow_workers(flow_id)
        finally:
            resume.set()
        with pytest.raises(ProcessWorkerTerminated):
            result.result(timeout=10)
    assert targeted == [str(task_id)]
    assert not marker.exists()
    assert not worker.process.is_alive()
    assert not registry.snapshot_for_flow(flow_id)


def test_start_failure_unregisters_worker(monkeypatch):
    registry = TaskProcessRegistry()
    flow_id = uuid4()

    def fail_start(process):
        raise OSError("spawn failed")

    monkeypatch.setattr(mp.get_context("spawn").Process, "start", fail_start)
    with pytest.raises(OSError, match="spawn failed"):
        run_in_registered_process(
            flow_run_id=flow_id, task_run_id=uuid4(), fn=int, registry=registry
        )
    assert registry.snapshot_for_flow(flow_id) == []
