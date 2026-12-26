# IronFlow Performance Methodology

For **Prefect vs IronFlow flow completion times** (synthetic A/B, caveats, and multipliers), see [Performance overview](PERFORMANCE_OVERVIEW.md).

This document describes the deterministic benchmark harness in `benchmarks/perf_matrix.py`.
The harness is designed for stable cross-commit comparison, regression detection, and CI use.

## Native release measurements

The [reviewed reference](performance/README.md) tracks six local SQLite workloads.
Run from the repository root with uv, stable Rust and a clean checkout.
`scripts/benchmark.py` builds the locked Cargo release library, replaces inherited
Python and engine paths, removes the database URL and validates both native bridges
and the Rust FSM SQLite binding. It uses temporary storage per sample. The default
database opened during shim import lives in a separate temporary working directory.
The underlying `benchmarks/perf_matrix.py run` entry point remains available for
development, but it cannot certify a release build. Its profile is recorded as unknown.
Use explicit output paths to avoid overwriting historical reports.

## Commands

Always use a **subcommand**: `run` or `compare` (there is no bare `perf_matrix.py` invocation).

- Run benchmark suite:
  - `uv run --locked --python 3.15 python scripts/benchmark.py run --preset full --out-json /tmp/full.json --out-md /tmp/full.md`
- Compare baseline vs candidate (both files must be **`run` outputs** — JSON **objects** with `aggregates`):
  - `python benchmarks/perf_matrix.py compare --baseline docs/perf_baseline_example.json --candidate docs/archive/perf/perf_candidate_example.json`

Do **not** use `docs/perf_comparison.json` (from `compare_prefect_vs_ironflow.py`) as an input to `compare`; that file is a JSON **array** and will be rejected with an explicit error.

Fast local loop:

- `uv run --locked --python 3.15 python scripts/benchmark.py run --preset lite --repetitions 1 --warmups 0 --jobs 2`

Transition-hook microbench (same `perf_matrix` harness; exercises real `@flow` / `@task` shim path with optional no-op hooks on flow, task, or both):

- `uv run --locked --python 3.15 python scripts/benchmark.py run --preset hook_micro --repetitions 3 --warmups 1 --jobs 1`
- `uv run --locked --python 3.15 python scripts/benchmark.py run --preset flow_map --repetitions 3 --warmups 1 --jobs 1`
- `uv run --locked --python 3.15 python scripts/benchmark.py run --preset flow_submit --repetitions 3 --warmups 1 --jobs 1`

CPU-bound user-task microbench (pure-Python `cpu_burn` bodies — **not** the control-plane lite gate). Compare **GIL 3.14** vs **free-threaded 3.14t** on `micro_map_cpu_threadpool`; `micro_map_cpu_processpool` is the documented GIL-era CPU baseline. Do not use `--preset lite` to judge 3.14t.

- `uv run --locked --python 3.15 python scripts/benchmark.py run --preset cpu_task --repetitions 3 --warmups 1 --jobs 1 --out-json /tmp/cpu_task.json --out-md /tmp/cpu_task.md`

Concurrency / FSM batch regression gate (FSM batch transitions + multi-reader mixed workload):

- `uv run --locked --python 3.15 python scripts/benchmark.py run --preset concurrency --repetitions 2 --warmups 1 --jobs 1`

Global / tag concurrency-limit gate (acquire/release microbench, CM contention, tagged map under slot cap):

- `uv run --locked --python 3.15 python scripts/benchmark.py run --preset gcl --repetitions 2 --warmups 1 --jobs 1`
- Metrics: `gcl.acquire_release_ms`, `gcl.cm_contention_ms`, `gcl.tag_map_ms`

Subflow regression gate (inline nested depth, deployment wait chain, nested DAG reads; full catalog adds cross-pool, fire-and-forget burst, cancel propagation):

- `uv run --locked --python 3.15 python scripts/benchmark.py run --preset subflow_lite --repetitions 1 --warmups 0 --jobs 2`
- `uv run --locked --python 3.15 python scripts/benchmark.py run --preset subflow --repetitions 3 --warmups 1 --jobs 2`

## Workload Dimensions

The recipe catalog spans:

- `flow_count` (small/medium/large)
- `tasks_per_flow` (narrow/wide)
- transition density (`task_events_per_task`: few/heavy)
- read-heavy vs write-heavy (`read_ratio`)
- mixed workload (`mixed=True`: concurrent read + write; optional `mixed_reader_count` for N reader threads)
- FSM batch path (`fsm_task_lifecycle=True`: `record_task_events_batch` with pending/running/completed instead of heartbeat events)
- cold start vs warm run (`cold_start`)
- optional **decorator transition-hook microbench** (`decorator_hook_profile` on select recipes): `flow_count` is timed shim iterations; `tasks_per_flow` is warmup iterations before the timer; profiles `none` / `flow` / `task` / `both` compare baseline vs no-op hooks.
- optional **decorator map microbench** (`decorator_map_width` on `micro_map_*`): `@flow` + `ThreadPoolTaskRunner` + `task.map()`.
- optional **decorator concurrent-submit microbench** (`decorator_submit_width` on `micro_submit_*`): N independent `task.submit()` calls on the shared per-flow thread pool; create / PENDING→RUNNING stay on the coordinating thread (Rust batch); COMPLETED is lock-serialized Rust `record_task_event` from workers. Counts include `rust_fsm_active`.
- optional **subflow microbench** (`subflow_profile` on `subflow_*` recipes): `flow_count` maps to depth/burst/child-count per profile; `tasks_per_flow` maps to fan-out or query iterations; `task_events_per_task` is timed sample iterations. Profiles: `inline_depth`, `deploy_wait_chain`, `deploy_cross_pool`, `fire_forget_burst`, `cancel_propagation`, `query_dag_nested`. Deployment profiles use multiple in-process workers per sample (same as production); Rust `bind_db` path is exercised when `IRONFLOW_USE_RUST_FSM=1` (default).

Use defaults for consistency (`--preset lite`, `--preset pr`, `--preset hook_micro`, `--preset flow_map`, `--preset flow_submit`, `--preset concurrency`, `--preset gcl`, `--preset subflow_lite`, `--preset subflow`, or `--preset full`) or override with:

- `--recipes small_narrow_few_write_cold,medium_wide_heavy_write_warm`
- `--repetitions 5 --warmups 2 --seed 20260416`
- `--jobs 2` (parallelize recipes across worker processes)

## Captured Metrics

For each recipe/iteration, the runner records:

- wall-clock duration
- throughput
  - `transitions_per_sec`
  - `tasks_per_sec`
  - `flows_per_sec`
- latency percentiles (p50/p95/p99) for critical operations
  - `create_flow`
  - `create_task`
  - `set_flow_state`
  - `record_task_event`
  - key read queries:
    - `query.list_flow_runs`
    - `query.list_task_runs`
    - `query.list_events`
    - `query.get_flow_run_detail`
  - for `micro_decorator_hooks_*` recipes: `decorator_hook_micro.invocation_ms` (per `@flow` invocation, including `@task.submit` work)
  - for `micro_map_*` recipes: `decorator_map_micro.invocation_ms` (per `@flow` with `ThreadPoolTaskRunner` map)
  - for `micro_submit_*` recipes: `decorator_submit_micro.invocation_ms` (per `@flow` with N concurrent independent `submit()` calls)
  - for `subflow_*` recipes: `subflow.inline_depth_ms`, `subflow.deploy_wait_ms`, `subflow.deploy_cross_pool_ms`, `subflow.fire_forget_burst_ms`, `subflow.cancel_propagation_ms`, `subflow.detail_query_ms`, `subflow.dag_query_ms` (per profile)
- process-level CPU and RSS memory
  - `process.cpu_seconds_used`
  - `process.rss_bytes_start/end/delta`
- SQLite growth and write amplification indicators
  - db/wal growth
  - `sqlite.bytes_per_write_op`

## Output Format

`run` command emits:

- machine-readable JSON (default `docs/perf_matrix_results.json`)
- markdown report (default `docs/perf_matrix_summary.md`)

JSON metadata includes:

- git commit SHA
- timestamp (UTC)
- OS
- Python version, CPU architecture, Rust compiler and build profile
- Persistence backend, Rust FSM activity and complete recipe parameters
- run seed, repetitions, warmups, jobs
- **`matrix_compare_key`** — canonical **benchmark mode** (e.g. `preset:lite`, `preset:full`, or `recipes:...` for a custom recipe set). Comparisons are valid **only** when baseline and candidate share the same key.
- **`matrix_mode`** — short human-readable label for the same mode

Legacy `run` JSON without these fields can still be compared: the key is inferred from `recipes` or from aggregate recipe names.

## Regression Detection

Use `compare` only with two artifacts produced by **`perf_matrix.py run`** (same workload family). If the baseline was captured with `--preset lite` and the candidate with `--preset full`, the tool **does not** emit fake regressions: it **skips** comparison and reports a mode mismatch (see exit `3` below).

```bash
python benchmarks/perf_matrix.py compare \
  --baseline docs/perf_baseline_example.json \
  --candidate docs/archive/perf/perf_candidate_example.json \
  --thresholds "latency_ms.create_flow.p95=0.10,latency_ms.set_flow_state.p95=0.10,throughput.transitions_per_sec.median=0.10,wall_clock_seconds.p95=0.10"
```

- Threshold values are ratio limits (0.10 = 10%).
- Latency/wall metrics regress when candidate is higher than threshold.
- Throughput metrics regress when candidate is lower than threshold.
- Exit codes:
  - `0` — compared; no regression
  - `2` — compared; regression detected (CI-friendly fail)
  - `3` — skipped due to incompatible modes, environment, sample counts, workload parameters or missing/invalid metrics. Inspect the reason before collecting new data.
  - `1` — input error (e.g. file is not a `perf_matrix` run object)

Outputs:

- JSON diff report (default `docs/perf_compare_report.json`)
- markdown diff report (default `docs/perf_compare_report.md`)

## CI Integration

Workflow: `.github/workflows/perf-benchmarks.yml`

- Relevant PRs run Lite on Linux with Python 3.15. Windows and macOS Lite run on the Monday schedule and manual dispatch. Each run uses three measured iterations, one warmup and one worker.
- Linux first checks out the base SHA and copies the candidate benchmark modules and launcher into that checkout. Both engines run the same workload on the same runner, sequentially. The base SHA identifies its engine source. The PR defines the measuring code. Linux also runs Subflow Lite.
- Regression thresholds produce advisory warnings. A skipped comparison also raises a warning. Build, native validation, workload and command failures fail their jobs.
- Main pushes, Monday at 06:00 UTC, and manual dispatch run Full, Subflow and Reference, with two warmups and five measured samples each. JSON and Markdown artifacts stay in Actions. Refresh the checked-in reference only after review.

## Interpretation

When reviewing changes:

- prioritize wall medians for small samples. Tail percentiles across only five runs are descriptive. Operation p95 is the median of the per-iteration operation p95 values. A dash means the operation is unavailable for that recipe.
- treat throughput and latency together (a throughput gain with large p95 latency regression is suspicious)
- check RSS and SQLite growth for long-run sustainability
- compare only like-for-like modes (`matrix_compare_key`), not different presets mixed in one `compare` call

## Anti-Flake Measures (Design Note)

- deterministic seeds per recipe and iteration
- fixed bounded recipe catalog for CI stability
- separate warmups from measured iterations
- medians and tail percentiles over repeated runs
- no unbounded background services in the core harness path

## Concurrency and Locking (Read/Write Contract)

IronFlow optimizes **read throughput** without sacrificing **single-writer determinism** on the FSM.
Agents and contributors must preserve this contract when touching `runtime.py` or the Rust FFI.

### Write path (must stay serialized per control plane)

- `InMemoryControlPlane` holds an `RLock` (`_lock`) around all mutations: flow/task creation, state transitions, event append, and Python SQLite writes.
- When `bind_db` is active (`_rust_db_bound`), Rust deployment FFI calls also acquire `_lock` so the Python and Rust SQLite connections do not write concurrently to the same file.
- Rust FSM calls (`ironflow_control`) take a **per-handle** mutex. Different engine handles can dispatch in parallel; a single handle is still single-writer.
- **Do not** remove the Python write lock or shard it by flow without an explicit determinism design — optimistic concurrency and transition tokens assume ordered application per plane.

### Read path (intentionally concurrent)

- List/detail query methods (`list_flow_runs`, `list_task_runs`, `list_events`, etc.) call `_query_rust()` **without** acquiring `_lock`.
- `ironflow_query` uses a **thread-local SQLite connection pool** (one reused connection per thread per database path) under WAL mode.
- Mixed `perf_matrix` recipes spawn one writer thread plus `mixed_reader_count` reader threads to regression-test this path.

### Task runners vs control plane

- `ThreadPoolTaskRunner` parallelizes **user task bodies** for both **`submit()`** and **`map()`** (shared per-flow thread pool for submit; map uses its own pool as today).
- `ProcessPoolTaskRunner` parallelizes **`map()`** only; `submit()` still runs synchronously on the coordinating thread (see **[How to choose a task runner](how-to/choose-task-runners.md)**).
- Control-plane create / PENDING→RUNNING registration stays on the coordinating thread (or under the control-plane lock); bodies may run in the pool, and COMPLETED/FAILED is recorded after the body finishes (lock-serialized).
- Do not expect task-runner threads to speed up **transition-heavy** benchmarks unless the workload is dominated by user Python in `submit` / `map` bodies.

### Batch APIs

- `set_flow_states_batch` and `record_task_events_batch` collapse multiple FSM transitions into one SQLite transaction (threshold: 2+ items).
- `@flow` / `@task` decorators and the `concurrency` perf preset exercise these paths; heartbeat-only workloads do not.

### Benchmark interpretation

- `--jobs N` parallelizes **recipes across processes**, not operations inside a recipe.
- Compare runs only when `metadata.matrix_compare_key` matches (e.g. `preset:concurrency` vs `preset:concurrency`).

See example regression artifacts:

- `docs/perf_baseline_example.json`
- `docs/archive/perf/perf_candidate_example.json`
- `docs/perf_compare_example.md`
- `docs/perf_design_note.md`