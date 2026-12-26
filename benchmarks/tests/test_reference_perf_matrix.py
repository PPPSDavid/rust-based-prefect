from unittest.mock import patch

import pytest
from prefect_compat.decorators import TaskWrapper

from benchmarks.perf_matrix import (
    _presets,
    _recipe_catalog,
    _run_recipe_iteration,
    canonical_matrix_compare_key,
)


def test_reference_preset() -> None:
    presets = _presets()
    names = presets["reference"]
    assert canonical_matrix_compare_key(names) == "preset:reference"
    assert names == [
        *presets["lite"],
        "micro_map_threadpool_500",
        "micro_chain_threadpool_100",
        "micro_submit_threadpool_wide",
        "subflow_inline_depth_3",
    ]
    assert set(names) <= _recipe_catalog().keys()
    assert set(names) & set(presets["full"]) == set(presets["lite"])


@pytest.mark.parametrize(("kind", "size"), [("map", 500), ("chain", 100)])
def test_reference_flow_counts(kind: str, size: int) -> None:
    recipe = _recipe_catalog()[f"micro_{kind}_threadpool_{size}"]
    method = "map" if kind == "map" else "submit"
    with patch.object(
        TaskWrapper, method, autospec=True, side_effect=getattr(TaskWrapper, method)
    ) as calls:
        sample = _run_recipe_iteration(recipe, seed=1, warmup=False)
    if kind == "map":
        assert calls.call_count == 1
        assert list(calls.call_args.args[1]) == list(range(size))
    else:
        assert calls.call_count == size
        assert calls.call_args_list[0].args[1] == 0
        for call in calls.call_args_list[1:]:
            assert call.kwargs["wait_for"] == [call.args[1]]
    assert sample.counts["tasks_created"] == size
    assert sample.counts["flows_created"] == 1
    assert sample.latency_ms[f"decorator_{kind}_micro.invocation_ms"]["p50"] > 0
