import pytest

from benchmarks.compare_prefect_vs_ironflow import engine_order, validate, worker_env


def test_alternating_order():
    assert engine_order(0) == ("ironflow", "prefect")
    assert engine_order(1) == ("prefect", "ironflow")


@pytest.mark.parametrize(("shape", "expected"), [("map", 10), ("chain", 4)])
def test_incomplete_or_wrong_tasks_fail(shape, expected):
    validate(shape, 4, expected, [3, 1, 2, 0])
    for inputs in ([0, 1, 2], [0, 1, 2, 2], [0, 1, 2, 3, 4]):
        with pytest.raises(ValueError):
            validate(shape, 4, expected, inputs)
    with pytest.raises(ValueError):
        validate(shape, 4, -1, list(range(4)))


def test_isolated_settings(tmp_path, monkeypatch):
    for key in (
        "IRONFLOW_DATABASE_URL",
        "PREFECT_API_URL",
        "PREFECT_API_KEY",
        "PYTHONPATH",
    ):
        monkeypatch.setenv(key, "stale")
    env = worker_env(tmp_path)
    assert "stale" not in env.values()
    assert env["PREFECT_HOME"] == str(tmp_path)


@pytest.mark.parametrize("shape", ["map", "chain"])
def test_shared_workload_on_checkout(shape, tmp_path, monkeypatch):
    import prefect_compat
    from prefect_compat import control_plane_registry
    from prefect_compat.task_runners import ThreadPoolTaskRunner

    from benchmarks.compare_prefect_vs_ironflow import measure
    from benchmarks.native_matrix import benchmark_plane, close_plane

    monkeypatch.delenv("IRONFLOW_DATABASE_URL", raising=False)
    plane = benchmark_plane(str(tmp_path / "run.jsonl"))
    monkeypatch.setattr(control_plane_registry, "_CONTROL_PLANE", plane)
    try:
        sample = measure(prefect_compat, ThreadPoolTaskRunner, shape, 7, 0)
        assert sample["tasks"] == 7
        assert sample["result"] == (28 if shape == "map" else 7)
        assert len(plane._tasks) == 12
    finally:
        close_plane(plane)


def test_record_check_waits_for_distinct_completed_tasks(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from benchmarks import compare_prefect_vs_ironflow as paired

    def task(key, done):
        return SimpleNamespace(id=key, state=SimpleNamespace(is_completed=lambda: done))

    client = MagicMock()
    client.__enter__.return_value = client
    client.read_task_runs.side_effect = [
        [task(1, True), task(1, True)],
        [task(1, True), task(2, False)],
        [task(1, True), task(2, True)],
    ]
    module = SimpleNamespace(get_client=lambda sync_client: client)
    monkeypatch.setattr(paired, "import_module", lambda name: module)
    monkeypatch.setattr(paired.time, "sleep", lambda seconds: None)
    paired.wait_for_prefect_records(2)
    assert client.read_task_runs.call_count == 3
