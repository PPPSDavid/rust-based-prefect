# IronFlow Deterministic Performance Matrix

- Generated: `2026-12-26T03:51:52.466732+00:00`
- Git SHA: `1df55446f3c72acbaed390694fef8dee096ce6c9`
- OS: `Linux-6.18.64-x86_64-with-glibc2.41`
- Python: `3.15.2`
- Rust: `rustc 1.101.0 (4fe83d837 2026-12-22)`, profile `release` on `x86_64`
- Store: `sqlite`, Rust FSM active: `True`
- Samples: 5 measured, 2 warmups, 1 worker(s), seed 20260416
- Benchmark mode: preset `reference` (`preset:reference`)
- Raw JSON: `baseline.json`

## Recipe Results

| Recipe | Wall median (s) | Wall p95 (s) | Transitions/s median | p95 create flow (ms) | p95 create task (ms) | p95 set flow state (ms) | p95 record task event (ms) | p95 read query (ms) | CPU sec p95 | RSS delta p95 (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| medium_narrow_heavy_mixed_warm | 0.3916 | 0.4231 | 306.41 | 2.531 | 0.818 | 1.009 | 0.034 | 1.237 | 0.285 | 205619 |
| micro_chain_threadpool_100 | 0.3217 | 0.3413 | — | — | — | — | — | — | 0.184 | 0 |
| micro_map_threadpool_500 | 1.3972 | 1.4819 | — | — | — | — | — | — | 0.684 | 104038 |
| micro_submit_threadpool_wide | 3.3081 | 3.3991 | — | — | — | — | — | — | 2.169 | 1183744 |
| small_narrow_few_write_cold | 0.0561 | 0.0766 | 534.42 | 2.633 | 0.809 | 1.035 | 0.034 | 0.572 | 0.041 | 131072 |
| subflow_inline_depth_3 | 0.1482 | 0.1737 | — | — | — | — | — | — | 0.079 | 0 |

## Anti-Flake Controls

- Deterministic random seed per recipe/iteration.
- Fixed recipe catalog with bounded sizes.
- Warmup iterations are excluded from aggregates.
- Metrics use medians/p95/p99 across multiple repetitions.
