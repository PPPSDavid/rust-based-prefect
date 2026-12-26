# Local flow completion time

How long does a Python caller wait for a small local workflow to finish?
We measured two synthetic flows with identical increment tasks on IronFlow
and Prefect OSS. Each engine had eight worker threads and a fresh local
SQLite database per pair. IronFlow used the in-process Rust release engine
with JSONL history. Prefect used its temporary local API server.

## Results

| Workload | IronFlow median (range) | Prefect median (range) | Ratio |
| --- | ---: | ---: | ---: |
| Map 500 | 1.463 s (0.994–1.552) | 2.692 s (2.536–2.803) | 1.84× |
| Chain 100 | 0.295 s (0.272–0.335) | 1.023 s (0.965–1.062) | 3.46× |

These are medians of six runs per engine and shape. The ratio divides the
Prefect median by the IronFlow median. Each map computes the sum of 500
incremented integers (125250). The chain passes one future to the next
100 times (final value 100). Each task body records its input. A sample fails
if any input is missing or duplicated, or if the result is incorrect.

[Raw paired samples](https://github.com/PPPSDavid/rust-based-prefect/blob/main/docs/perf_comparison.json)
include per-run seconds, task counts, versions and the measurement commit.

## What the clock includes

- **Start** immediately before the decorated flow call after a five-task warmup of that shape.
- **Stop** when the flow returns its fully resolved result. This includes task submissions, scheduling, waits and local orchestration. No server startup, package imports, compilation or teardown are timed.
- **Validation** checks 610 completed tasks per engine and pair, including ten warmup tasks. Prefect's event recorder runs asynchronously. We wait for completed records via its API before timing each shape and again before teardown. IronFlow checks the control plane's task states. These checks happen outside the timer.

One pair overlapped a local build and was rerun in full with the same order. Only its replacement is included.

The two engines run sequentially in separate processes and environments.
Odd pairs run IronFlow then Prefect, map then chain. Even pairs reverse
both orders. Each process runs both shapes on the same local store.
The test environment used Linux x86_64 with a four-CPU quota, CPython
3.12.14, Prefect 3.9.9 and IronFlow 0.3.0 built from source.

## Limits

The in-process and local-server architectures have different persistence and
observability costs. This experiment measures the caller's experience only.
It cannot establish durable write throughput, task-body acceleration, feature
parity or results for remote deployments, Prefect Cloud or IronFlow HTTP.
Long-running tasks can dominate end-to-end time. See [Compatibility](compatibility.md).

The previous report compared observed IronFlow events with estimated Prefect
transitions. Its ratios have been retired. The historical data remains in
`docs/archive/perf/legacy_transitions.json`.

## Reproduce on Linux

From the repository root with uv and a Rust toolchain, create a separate
environment for Prefect. Match Python patch versions across environments.

```bash
uv venv --python 3.12.14 /tmp/ironflow-prefect-ab
uv pip install --python /tmp/ironflow-prefect-ab/bin/python 'prefect==3.9.9'
uv run --locked --python 3.12.14 python benchmarks/compare_prefect_vs_ironflow.py \
  --prefect-python /tmp/ironflow-prefect-ab/bin/python \
  --pairs 6 --out /tmp/paired.json
```

Keep the machine idle. Preserve every pair and report the spread. Prefect
transitive dependencies are resolved at installation time. Use the separate
`scripts/benchmark.py` matrix for IronFlow regression tracking.
