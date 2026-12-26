"""Recipes and preset membership for the performance matrix."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WorkloadRecipe:
    name: str
    flow_count: int
    tasks_per_flow: int
    task_events_per_task: int
    read_ratio: float
    mixed: bool
    cold_start: bool
    sqlite_enabled: bool
    # When set, ``_run_recipe_iteration`` runs the Prefect-compat ``@flow`` / ``@task`` path
    # (including transition hooks) instead of raw control-plane calls. ``flow_count`` is
    # timed iterations per sample; ``tasks_per_flow`` is warmup iterations before the timer.
    decorator_hook_profile: str | None = None
    # When set, run ``@flow`` with ``ThreadPoolTaskRunner`` map workloads (``tasks_per_flow`` = map width).
    decorator_map_width: int | None = None
    # When set, run ``@flow`` with N independent concurrent ``task.submit()`` calls (thread pool).
    decorator_submit_width: int | None = None
    # Subflow benchmark profile (inline depth, deploy wait chain, etc.).
    subflow_profile: str | None = None
    # Concurrent reader threads in mixed recipes (writers always use one thread).
    mixed_reader_count: int = 1
    # Exercise FSM batch APIs (task_pending/running/completed) instead of heartbeat events.
    fsm_task_lifecycle: bool = False
    # Global concurrency limit microbench profile (``concurrency`` CM or tagged map).
    gcl_profile: str | None = None
    # When set, microbench Rust ``resolve_flow_terminal_state`` over N synthetic children.
    resolve_terminal_children: int | None = None
    # CPU-bound ``cpu_burn`` bodies (GIL vs 3.14t / process-pool comparison).
    cpu_bound: bool = False
    # ``thread`` or ``process`` — only used when ``cpu_bound`` is true.
    map_runner: str = "thread"
    # Reference flows use tasks_per_flow for the actual task count, without internal warmups.
    reference_flow: str | None = None


def _recipe_catalog() -> dict[str, WorkloadRecipe]:
    return {
        "small_narrow_few_write_cold": WorkloadRecipe(
            name="small_narrow_few_write_cold",
            flow_count=10,
            tasks_per_flow=4,
            task_events_per_task=1,
            read_ratio=0.10,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
        ),
        "medium_wide_heavy_write_warm": WorkloadRecipe(
            name="medium_wide_heavy_write_warm",
            flow_count=50,
            tasks_per_flow=20,
            task_events_per_task=4,
            read_ratio=0.15,
            mixed=False,
            cold_start=False,
            sqlite_enabled=True,
        ),
        "large_wide_heavy_read_warm": WorkloadRecipe(
            name="large_wide_heavy_read_warm",
            flow_count=120,
            tasks_per_flow=24,
            task_events_per_task=3,
            read_ratio=0.80,
            mixed=False,
            cold_start=False,
            sqlite_enabled=True,
        ),
        "medium_narrow_heavy_mixed_warm": WorkloadRecipe(
            name="medium_narrow_heavy_mixed_warm",
            flow_count=40,
            tasks_per_flow=8,
            task_events_per_task=5,
            read_ratio=0.50,
            mixed=True,
            cold_start=False,
            sqlite_enabled=True,
        ),
        "medium_narrow_heavy_mixed_2readers_warm": WorkloadRecipe(
            name="medium_narrow_heavy_mixed_2readers_warm",
            flow_count=40,
            tasks_per_flow=8,
            task_events_per_task=5,
            read_ratio=0.50,
            mixed=True,
            cold_start=False,
            sqlite_enabled=True,
            mixed_reader_count=2,
        ),
        "medium_narrow_fsm_batch_warm": WorkloadRecipe(
            name="medium_narrow_fsm_batch_warm",
            flow_count=40,
            tasks_per_flow=8,
            task_events_per_task=3,
            read_ratio=0.20,
            mixed=False,
            cold_start=False,
            sqlite_enabled=True,
            fsm_task_lifecycle=True,
        ),
        "small_wide_few_mixed_cold": WorkloadRecipe(
            name="small_wide_few_mixed_cold",
            flow_count=15,
            tasks_per_flow=16,
            task_events_per_task=1,
            read_ratio=0.50,
            mixed=True,
            cold_start=True,
            sqlite_enabled=True,
        ),
        # Decorator-path microbench: baseline vs light no-op transition hooks on flow and/or task.
        "micro_decorator_hooks_none": WorkloadRecipe(
            name="micro_decorator_hooks_none",
            flow_count=40,
            tasks_per_flow=10,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_hook_profile="none",
        ),
        "micro_decorator_hooks_flow_noop": WorkloadRecipe(
            name="micro_decorator_hooks_flow_noop",
            flow_count=40,
            tasks_per_flow=10,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_hook_profile="flow",
        ),
        "micro_decorator_hooks_task_noop": WorkloadRecipe(
            name="micro_decorator_hooks_task_noop",
            flow_count=40,
            tasks_per_flow=10,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_hook_profile="task",
        ),
        "micro_decorator_hooks_both_noop": WorkloadRecipe(
            name="micro_decorator_hooks_both_noop",
            flow_count=40,
            tasks_per_flow=10,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_hook_profile="both",
        ),
        "micro_map_threadpool_500": WorkloadRecipe(
            name="micro_map_threadpool_500",
            flow_count=1,
            tasks_per_flow=500,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            reference_flow="map",
        ),
        "micro_chain_threadpool_100": WorkloadRecipe(
            name="micro_chain_threadpool_100",
            flow_count=1,
            tasks_per_flow=100,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            reference_flow="chain",
        ),
        "micro_map_threadpool_narrow": WorkloadRecipe(
            name="micro_map_threadpool_narrow",
            flow_count=20,
            tasks_per_flow=2,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_map_width=10,
        ),
        "micro_map_threadpool_wide": WorkloadRecipe(
            name="micro_map_threadpool_wide",
            flow_count=10,
            tasks_per_flow=1,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_map_width=100,
        ),
        "micro_submit_threadpool_narrow": WorkloadRecipe(
            name="micro_submit_threadpool_narrow",
            flow_count=20,
            tasks_per_flow=2,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_submit_width=10,
        ),
        "micro_submit_threadpool_wide": WorkloadRecipe(
            name="micro_submit_threadpool_wide",
            flow_count=10,
            tasks_per_flow=1,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_submit_width=100,
        ),
        "micro_map_cpu_threadpool": WorkloadRecipe(
            name="micro_map_cpu_threadpool",
            flow_count=4,
            tasks_per_flow=1,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_map_width=8,
            cpu_bound=True,
            map_runner="thread",
        ),
        "micro_map_cpu_processpool": WorkloadRecipe(
            name="micro_map_cpu_processpool",
            flow_count=4,
            tasks_per_flow=1,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_map_width=8,
            cpu_bound=True,
            map_runner="process",
        ),
        "micro_submit_cpu_threadpool": WorkloadRecipe(
            name="micro_submit_cpu_threadpool",
            flow_count=4,
            tasks_per_flow=1,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            decorator_submit_width=8,
            cpu_bound=True,
            map_runner="thread",
        ),
        "gcl_cm_contention": WorkloadRecipe(
            name="gcl_cm_contention",
            flow_count=20,
            tasks_per_flow=8,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            gcl_profile="cm_contention",
        ),
        "gcl_tag_map_cap": WorkloadRecipe(
            name="gcl_tag_map_cap",
            flow_count=10,
            tasks_per_flow=16,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            gcl_profile="tag_map",
        ),
        "gcl_acquire_micro": WorkloadRecipe(
            name="gcl_acquire_micro",
            flow_count=200,
            tasks_per_flow=1,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            gcl_profile="acquire_micro",
        ),
        "subflow_inline_depth_3": WorkloadRecipe(
            name="subflow_inline_depth_3",
            flow_count=3,
            tasks_per_flow=10,
            task_events_per_task=3,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            subflow_profile="inline_depth",
        ),
        "subflow_deploy_wait_chain": WorkloadRecipe(
            name="subflow_deploy_wait_chain",
            flow_count=3,
            tasks_per_flow=1,
            task_events_per_task=3,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            subflow_profile="deploy_wait_chain",
        ),
        "subflow_deploy_cross_pool": WorkloadRecipe(
            name="subflow_deploy_cross_pool",
            flow_count=1,
            tasks_per_flow=3,
            task_events_per_task=2,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            subflow_profile="deploy_cross_pool",
        ),
        "subflow_fire_forget_burst": WorkloadRecipe(
            name="subflow_fire_forget_burst",
            flow_count=50,
            tasks_per_flow=1,
            task_events_per_task=3,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            subflow_profile="fire_forget_burst",
        ),
        "subflow_cancel_propagation": WorkloadRecipe(
            name="subflow_cancel_propagation",
            flow_count=5,
            tasks_per_flow=1,
            task_events_per_task=2,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            subflow_profile="cancel_propagation",
        ),
        "subflow_query_dag_nested": WorkloadRecipe(
            name="subflow_query_dag_nested",
            flow_count=3,
            tasks_per_flow=25,
            task_events_per_task=1,
            read_ratio=0.0,
            mixed=False,
            cold_start=False,
            sqlite_enabled=True,
            subflow_profile="query_dag_nested",
        ),
        "resolve_terminal_micro": WorkloadRecipe(
            name="resolve_terminal_micro",
            flow_count=200,
            tasks_per_flow=64,
            task_events_per_task=0,
            read_ratio=0.0,
            mixed=False,
            cold_start=True,
            sqlite_enabled=True,
            resolve_terminal_children=64,
        ),
    }


def _presets() -> dict[str, list[str]]:
    return {
        "lite": [
            "small_narrow_few_write_cold",
            "medium_narrow_heavy_mixed_warm",
        ],
        "reference": [
            "small_narrow_few_write_cold",
            "medium_narrow_heavy_mixed_warm",
            "micro_map_threadpool_500",
            "micro_chain_threadpool_100",
            "micro_submit_threadpool_wide",
            "subflow_inline_depth_3",
        ],
        "pr": [
            "small_narrow_few_write_cold",
            "medium_wide_heavy_write_warm",
            "medium_narrow_heavy_mixed_warm",
        ],
        "hook_micro": [
            "micro_decorator_hooks_none",
            "micro_decorator_hooks_flow_noop",
            "micro_decorator_hooks_task_noop",
            "micro_decorator_hooks_both_noop",
        ],
        "flow_map": [
            "micro_map_threadpool_narrow",
            "micro_map_threadpool_wide",
        ],
        "flow_submit": [
            "micro_submit_threadpool_narrow",
            "micro_submit_threadpool_wide",
        ],
        "cpu_task": [
            "micro_map_cpu_threadpool",
            "micro_map_cpu_processpool",
            "micro_submit_cpu_threadpool",
        ],
        "concurrency": [
            "medium_narrow_fsm_batch_warm",
            "medium_narrow_heavy_mixed_2readers_warm",
        ],
        "gcl": [
            "gcl_acquire_micro",
            "gcl_cm_contention",
            "gcl_tag_map_cap",
        ],
        "subflow_lite": [
            "subflow_inline_depth_3",
            "subflow_deploy_wait_chain",
            "subflow_query_dag_nested",
        ],
        "subflow": [
            "subflow_inline_depth_3",
            "subflow_deploy_wait_chain",
            "subflow_deploy_cross_pool",
            "subflow_fire_forget_burst",
            "subflow_cancel_propagation",
            "subflow_query_dag_nested",
        ],
        "final_state": [
            "resolve_terminal_micro",
        ],
        "full": [
            k
            for k in _recipe_catalog().keys()
            if not k.startswith("micro_decorator_hooks_")
            and not k.startswith("micro_chain_")
            and not k.startswith("micro_map_")
            and not k.startswith("micro_submit_")
            and not k.startswith("subflow_")
            and not k.startswith("gcl_")
            and not k.startswith("resolve_terminal_")
        ],
    }
