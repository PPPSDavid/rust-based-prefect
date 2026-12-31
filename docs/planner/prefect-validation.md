# Prefect compatibility evidence

Use these checks to distinguish a change in extraction from a disagreement
with the engine. They exercise the public static analyzer from this checkout.
No Prefect installation is required for ordinary tests.

## Reproduce the report

Run from the repository root with Python 3.12 and the locked dev environment.

```bash
uv sync --locked --group dev
PYTHONPATH=dagprism/src uv run --locked python -m benchmarks.dagprism
uv run --locked python -m pytest benchmarks/tests/test_dagprism_validation.py
```

The command prints JSON. The default mode replays checked-in normalized
observations. To capture fresh observations, install the pinned engine in a
separate environment. The following commands use a POSIX shell.

```bash
uv venv --python 3.12 /tmp/dagprism-prefect
uv pip install --python /tmp/dagprism-prefect/bin/python 'prefect==3.9.9'
PYTHONPATH=dagprism/src uv run --locked python -m benchmarks.dagprism \\
  --prefect-python /tmp/dagprism-prefect/bin/python
```

Live mode requires POSIX process groups and starts a local Prefect test server with temporary storage. Only
[reviewed probes](../../benchmarks/dagprism/flows.py) are executed. There
is no user-provided source option. Use a trusted checkout and interpreter.
The worker requires Prefect 3.9.9 and waits for completed task records.
The engine version is pinned but its transitive dependencies can change.

## Upstream source snapshots

The [manifest](../../benchmarks/dagprism/upstream/manifest.json) identifies
each source by immutable GitHub URL, SHA-256, and entrypoint. The snapshots
are Apache-2.0 examples from two Prefect repositories. Read the
[attribution](../../benchmarks/dagprism/upstream/README.md) before updating.
Keep these files as text. Several examples access external systems.

| Entrypoint | Status | Logical nodes | Reviewed observation |
| --- | --- | ---: | --- |
| `my_first_flow` | complete | 1 | One blocking task |
| `hello` | complete | 0 | A simple greeting prints a flow parameter without calling tasks |
| `process_image` | partial | 3 | Both task transitions survive, logging is unresolved |
| `scrape` | partial | 2 | Guarded calls with input-dependent iteration count |
| `etl` | partial | 3 | List accumulation obscures a fetch-to-conversion edge |
| `extract` | partial | 2 | Unknown map width and further mapping inside a task |
| `database_cleanup_flow` | partial | 2 | Two alternative opaque subflows |
| `run_asset_pipeline` | partial | 3 | Three materializations have data and precedence edges. Output formatting indexes the result |
| `repo_info` | partial | 2 | Two blocking tasks. Formatting calls `len` and indexes a result |

Two of nine reports are complete. This measures coverage on a small,
deliberately varied collection. The offline gate detects changes in counts,
logical relations and diagnostic codes. A matching snapshot can still have
known omissions. These examples were never run to establish ground truth.

### What changed in coverage

On the original eight snapshots, the greeting moves from partial to complete
and the asset example recovers both data dependencies. The ninth snapshot,
`03_tasks.py.txt`, checks that a more complicated print expression still
produces diagnostics. These are static checks only.

Prefect 3.9.9 implements
[`MaterializingTask`](https://github.com/PrefectHQ/prefect/blob/fcb26ef4c0e029b7f374c0099aa056c663e56e50/src/prefect/tasks.py#L2234)
as a task. DagPrism models calls to it, excluding asset lineage or cache hits.
It accepts `from prefect.assets import materialize` and aliases, with a
single string key or a variable assigned `Asset(key="...")` and an optional
literal task name. A standalone unshadowed `print` of a single string, or an
f-string interpolating only flow parameters without format specs or conversions,
does not add a task. The model assumes ordinary parameter formatting and does
not inspect implicit Python hooks.

Run `python -m pytest dagprism/tests/test_generated_workflows.py` to enumerate
all 62 chains of one through five calls to two identically named task definitions.
The tests check identity, data edges, repeated serialization and local renaming.
Another 36 signed ranges compare paired map counts against Python's `range`
and check that replacing a bound with input data leaves the total unknown.

## Controlled execution

Task functions carry a literal site label used as the Prefect task run name.
The static side resolves the function at each definition coordinate and reads
the label at the invocation coordinate. The runtime side resolves task keys
to the original functions, including two with identical display names. It
groups records by flow run ID and follows upstream task run IDs in
`task_inputs`. Ordinary inputs give data edges and `wait_for` gives explicit
precedence. Each typed site pair retains a coverage triple counting distinct source runs,
distinct target runs and distinct run pairs. A three-item pairwise edge
requires `[3, 3, 3]`. Collecting all three requires `[3, 1, 3]`. These counts
can detect missing links and all-to-all fan-out but cannot distinguish
permutations of the three inputs.
The probes avoid implicit blocking order between tasks, which these records
cannot independently establish. The check does not verify scheduling,
timing, retries or individual mapped instance pairing.

For each complete prediction compare the entire active site-to-definition
mapping, every site count and the total, and the set of typed relations.
Zero-width maps have no observable task runs. A complete report with any
mismatch counts once as a false complete. Divide by the number of complete
predictions. Partial predictions are separate. Their expected diagnostics
and any claimed total must hold. A formerly complete probe becoming partial
also fails the check.

## Recorded results on Prefect 3.9.9

The 16 controlled executions produced 50 completed task runs. All eleven complete
predictions matched on definitions, cardinality and dependencies (11/11
each). The false-complete rate was **0/11**. Five partial predictions
met their diagnostic expectations and were excluded from those denominators.
These figures apply only to the controlled probes. They do not estimate
accuracy on arbitrary projects.

| Probe | Static | Planned | Observed | Evidence |
| --- | --- | ---: | ---: | --- |
| `same_definition` | complete | 6 | 6 | Three submissions and a three-item map share one function |
| `chain` | complete | 2 | 2 | Both data and explicit wait from the same upstream |
| `diamond` | complete | 4 | 4 | Two tasks share a display name, four distinct data relations |
| `barrier` | complete | 2 | 2 | Explicit wait without data |
| `empty` | complete | 1 | 1 | Empty map followed by one submission |
| `mapped` | complete | 7 | 7 | Three pairwise links and a three-to-one collection |
| `zipped` | complete | 2 | 2 | Two equal-length inputs |
| `shared` | complete | 2 | 2 | A shared list of length three is excluded from the length check |
| `repeated` | complete | 6 | 6 | Three loop visits to a two-item map |
| `helper` | complete | 2 | 2 | Data enters a helper and reaches its task |
| `true_arm` | partial | unknown | 3 | Runtime flag selects the map |
| `false_arm` | partial | unknown | 1 | Same source, other branch |
| `runtime_input` | partial | unknown | 4 | Runtime list supplies the missing length |
| `carried` | partial | 4 | 4 | Correct count, unresolved dependency across iterations |
| `accumulation` | complete | 4 | 4 | Three page futures feed one table task through a list |
| `unconsumed` | partial | unknown | 0 | Creating a generator does not consume it |

The accumulation probe reduces a pattern from `run_api_sourced_etl.py`
to local operations and uses submissions so Prefect records explicit inputs.
The analyzer now connects the repeated page site to the table site with a
single `collect` edge. Prefect records three distinct upstream runs for that
edge. The original ETL uses a more complex loop and remains partial.
The carried probe also demonstrates why a known total
alone cannot certify dependency accuracy.

## Interpreting and refreshing the baseline

The [recording](../../benchmarks/dagprism/prefect-runs.json) contains the
engine version, a digest of the fixture and case files, and normalized task
observations. It omits UUIDs and timing. No analyzer output is used to
generate those observations. One or more comparisons failing returns a
nonzero status. A stale fixture digest, a missing case or an incomplete
Prefect run is also a failure.

To review fresh records add `--save-observations /tmp/new-runs.json`
to the live command, using a new filename. Inspect the diff against the
recording before updating it. The file is saved before checking for drift.
A changed snapshot or newly supported partial case requires review of
the fixture, expected diagnostics and the matrix. Avoid accepting changed
counts solely to make the comparison pass.
