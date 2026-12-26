# Native performance reference

[Results](baseline.md) · [Raw samples](baseline.json) · [Methodology](../perf_methodology.md)

This is the internal reference for IronFlow with the Rust release engine and local SQLite.
The earlier `docs/perf_matrix_*` snapshots and `docs/archive/perf/` are historical.
The Prefect comparison uses different workloads and units.

## Reproduce

From a clean checkout with uv and stable Rust, use a quiet machine and run sequentially.
The [recorded engine and harness](https://github.com/PPPSDavid/rust-based-prefect/commit/1df55446f3c72acbaed390694fef8dee096ce6c9)
used CPython 3.15.2 and rustc 1.101.0 in a Linux x86_64 container with a four-CPU quota.
Use the same host and toolchain for a comparison. Matching metadata cannot establish equal hardware or load.

```bash
for run in first repeat; do
  uv run --locked --python 3.15.2 python scripts/benchmark.py run \
    --preset reference --repetitions 5 --warmups 2 --jobs 1 --seed 20260416 \
    --out-json "/tmp/$run.json" --out-md "/tmp/$run.md"
done
uv run --locked --python 3.15.2 python benchmarks/perf_matrix.py compare \
  --baseline /tmp/first.json --candidate /tmp/repeat.json \
  --out-json /tmp/delta.json --out-md /tmp/delta.md
```

## Repeatability on the same commit

Both passes used identical seeds and recipe settings. Each number is the median elapsed
time for a complete sample across five measured iterations. The first pass was retained
as the reference. Positive deltas mean the second pass took longer.

| Workload | First (ms) | Repeat (ms) | Change |
| --- | ---: | ---: | ---: |
| Mixed reads and writes, 40 flows | 391.6 | 330.1 | −15.7% |
| 100 dependent increments | 321.7 | 305.1 | −5.2% |
| Map over 500 inputs | 1397.2 | 1325.1 | −5.2% |
| 10 flows with 100 independent submissions each | 3308.1 | 3240.0 | −2.1% |
| Cold control plane, 10 flows | 56.1 | 68.1 | +21.3% |
| Three nested runs, each with a root, three descendants and ten tasks | 148.2 | 154.7 | +4.4% |

Cold means the sample starts with a fresh database and no preparatory flow.
Timing excludes interpreter launch, compilation and control-plane construction.
The mixed case primes the plane. Wide submission uses one untimed invocation
before its ten timed flows. Map and chain each time one complete flow per sample.
Only compare the same row across runs. Different recipes perform different amounts of work.

The default comparison flagged 3 of 12 metrics on this unchanged code (exit 2).
All were in the cold workload. Create-flow p95 rose 20.09%, state-update p95 rose
14.65% and median flow transitions per second fell 17.57%. The comparator uses
wall p95 alongside operation latency and throughput, while this table shows wall medians.
Two passes cannot establish a reliable regression threshold. Repeat flagged
measurements on the same machine before investigating a code change.

## Refresh policy

Keep routine results as CI artifacts. For an intentional refresh, commit the harness
and engine first, rerun both passes, and review the metadata, sample counts and noise.
Generate the first pass with `--out-json docs/performance/baseline.json --out-md docs/performance/baseline.md`.
Update the table and commit the reviewed reports separately. Keep raw machine paths
and credentials out of public reports.
