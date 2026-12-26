"""Check the legacy planner boundary through the shim and persisted DAG."""

from datetime import timedelta

from prefect_compat import deployment_ref, gate, task
from prefect_compat.forecast_compile import _compile_forecast_for_flow_uncached
from prefect_compat.runtime import InMemoryControlPlane


def test_renamed_flow_forecast_survives_manifest_round_trip(tmp_path) -> None:
    @task(name="cleanup")
    def clean() -> None:
        raise AssertionError("forecasting must never run the task")

    def pipeline() -> None:
        first = clean.submit()
        second = clean.submit(wait_for=[first])
        barrier = gate(name="monthly")
        barrier.submit(after=timedelta(minutes=1), wait_for=[second])
        deployment_ref("child").submit()

    info = _compile_forecast_for_flow_uncached(pipeline, "renamed")
    assert info["source"] == "forecast", info["warnings"]
    assert info["manifest"]["flow_name"] == "renamed"

    plane = InMemoryControlPlane(history_path=str(tmp_path / "forecast.jsonl"))
    run = plane.create_flow_run("renamed")
    plane.save_flow_manifest(run.run_id, **info)
    dag = plane.get_flow_run_dag(run.run_id)

    assert dag["source"] == "forecast"
    assert dag["fallback_required"] is False
    assert dag["warnings"] == []
    assert dag["forecast"]["task_count"] == 4
    assert [(node["task_name"], node["label"]) for node in dag["nodes"]] == [
        ("cleanup", "cleanup-0"),
        ("cleanup", "cleanup-1"),
        ("gate:monthly", "gate:monthly-0"),
        ("subflow:child", "subflow:child-0"),
    ]
    assert dag["nodes"][2]["kind"] == "gate_task"
    assert dag["edges"] == [
        {"from": "n1", "to": "n2"},
        {"from": "n2", "to": "n3"},
    ]
