# DagPrism performance and agent context baseline

## Reproduce

Use a clean Git checkout on POSIX with Python 3.12 and the locked dev group.
Run from the repository root. Project CLI measurements require no-follow
directory descriptors. This benchmark runs no target code, server or network
requests. It writes two reports, replacing the given basename's `.json` and
`.md` files.

```bash
PYTHONPATH=dagprism/src uv run --locked python -m benchmarks.dagprism.performance \
  --repetitions 3 --out /tmp/dagprism
```

For exact payload token counts, install the optional tokenizer in a scratch
directory. Node and npm are only required for this mode. No model or API key
is involved.

```bash
tokens_dir=$(mktemp -d)
npm install --prefix "$tokens_dir" --ignore-scripts --no-audit --no-fund js-tiktoken@1.0.21
NODE_PATH="$tokens_dir/node_modules" PYTHONPATH=dagprism/src \
  uv run --locked python -m benchmarks.dagprism.performance \
  --tokens --repetitions 7 --out /tmp/dagprism-tokens
```

## Interpret the report

The harness first runs the [offline compatibility checks](prefect-validation.md).
Inspect the raw `quality` rows for expected diagnostics, exact matches by
dimension and false complete counts. Only complete probes are scored for
exact matching. Upstream snapshots measure coverage. Input drift, unexpected
analysis results or disagreement between CLI and SDK fail the command. Timing
differences never fail it.

Each scale case checks logical nodes, edges and planned task invocations.
Linear chains and independent submissions have 10, 100 and 1,000 call sites.
A single map has 1,000, 100,000 or 1,000,000 planned invocations. Project
snapshots have 1, 10 or 100 modules including the entry file, with one
submission per module and a flat import structure.

- **SDK** measures warm in-memory analysis through canonical JSON serialization.
  A separate pass records peak Python allocations with `tracemalloc`, excluding
  input generation, native memory and interpreter startup.
- **CLI** measures a fresh process per trial including interpreter imports, file
  reads and JSON transport. Files are staged before timing. Filesystem caches
  may be warm. Use the same interpreter, checkout layout and machine when
  comparing revisions.
- **A/A** repeats each batch on the same build. Tables show the first median
  and the second median's signed change relative to it. JSON includes both
  sample sets and first-batch inclusive p95 (null for one sample). Use one
  repetition for smoke checks only. Repeat on an idle host before interpreting
  small differences. No automatic regression threshold is applied.

## Payload accounting

The optional `token_context` section counts ordinary text with `o200k_base`.
Each pinned upstream example and each distinct controlled entrypoint contributes
one query. Distinct queries in the same module are charged independently.
Compare like inputs by entrypoint and revision. Adding a probe to a shared
module changes even the full-file cost of existing queries.

| Payload | What it contains |
| --- | --- |
| source | Entire source file |
| focused | Imports and recursively named top-level definitions, including decorators |
| text | CLI text output |
| full_json | CLI 0.1 JSON verified against the SDK |
| summary and graph | Canonical SDK projections when the checkout exports `project_report` |

The focused baseline is optimistic. It ignores globals, shadowing and dynamic
imports. For a count query that falls back to focused source whenever the
planned total is null, add `unknown_focused_tokens` to the selected tool
payload. Zero is a known count. Inspect partial results separately since a
known count does not prove all dependencies. These figures exclude prompts,
tool schemas, model responses, retries and caching. They cannot establish
task success, end-to-end agent latency or monetary savings.
