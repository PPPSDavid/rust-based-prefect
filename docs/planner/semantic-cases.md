# Planner semantic cases

These 92 cases are a regression backlog. The **target** column describes what a
test should establish. The **phase** column says where to test it. A phase
assignment alone gives no evidence of coverage. See the
[current forecast behavior](../concepts/dag-and-forecast.md) for the supported
subset and [reproductions](#reproductions) for four observed IronFlow behaviors.

Count planned task calls for one normal execution of the entry point, excluding
retries, cache effects and failures. A **definition** can have several **call
sites**. A site can contribute zero, one or many **calls**. Use `null` for an
unknown count. A known count at a site does not establish that execution reaches it.

- **Contract** checks a hand-built intermediate representation (IR).
- **Extraction** checks the graph inferred from source.
- **Comparison** checks against an actual Prefect run.
- **Runtime** and **UI** cover run attribution and graph presentation separately.
- **Later** marks deferred work, including potential adapters.

See the [Prefect validation matrix](prefect-validation.md) for pinned source
examples and separately recorded runtime probes. Airflow, Dagster and Temporal illustrate what
the model should be able to express. They imply no adapter support.

## Prefect

The [control flow tests](../../dagprism/tests/test_control_flow.py) and
[repetition tests](../../dagprism/tests/test_repetitions.py) exercise
P08, P10 and P11 without running a workflow. The [controlled runs](../../benchmarks/dagprism/cases.py)
cover P01, P02, P05, P07, P08, P10, P11 and C01. Partial cases check
that the analyzer reports its limits.

References include the [task API](https://docs.prefect.io/v3/api-ref/python/prefect-tasks)
and [task implementation](https://github.com/PrefectHQ/prefect/blob/main/src/prefect/tasks.py).

| ID | Input | Target | Phase |
| --- | --- | --- | --- |
| P01 | Three separate `clean.submit` sites and one `clean.map` over three items | One definition, four sites, six calls. Attach dependencies to sites. | Contract, Extraction, Comparison |
| P02 | Two differently bound tasks with the same decorator name | Keep two definitions even when their display names match. | Contract, Extraction |
| P03 | Call both `clean` and `alias` after `alias = clean`, then rebind `alias` | Share the definition only until rebinding. | Extraction |
| P04 | Wrap one function with two task configurations or use `with_options` | Keep wrappers distinct even at the same function location. Mark identity partial when unresolved. | Contract, Later |
| P05 | Map over `[]` and over an input of unknown length | Preserve both sites with counts `0` and `null`, respectively. | Contract, Extraction, Comparison |
| P06 | Map over inputs of lengths two and three | Report a length mismatch if both inputs are known to be mapped. Otherwise mark analysis partial. Never truncate. | Extraction |
| P07 | Map over two items alongside an explicitly `unmapped` list | Exclude the broadcast list from length checks. If the annotation is unresolved, leave the mapping uncertain. | Extraction |
| P08 | Map over 500 items inside `if flag` | Count 500 calls when reached. The entry total is `null` for an unknown flag. | Contract, Extraction |
| P09 | Two sequential synchronous calls versus two independent submissions | Preserve blocking order for synchronous calls. Independent submissions give no guarantee of parallel execution. | Contract, Extraction |
| P10 | Three loop iterations, each mapping over two items | One site, two calls per iteration, six total. An unknown trip count makes the total `null`. | Contract, Extraction |
| P11 | Each iteration consumes the previous iteration's future | Mark dependency analysis partial if the loop-carried relation cannot be represented. Avoid a self-loop. | Contract, Extraction |
| P12 | Thread pool `executor.submit` or a locally shadowed decorator | Exclude proven non-task calls. Diagnose ambiguous bindings. | Extraction |
| P13 | Call one subflow at two sites | Keep two references. The internal task count remains unknown for an unexpanded subflow. | Contract, Later |

## IronFlow

The [DAG projection](https://github.com/PPPSDavid/rust-based-prefect/blob/29e751a/python-shim/src/prefect_compat/control_plane/dag.py#L198-L254),
[planned ID allocation](https://github.com/PPPSDavid/rust-based-prefect/blob/29e751a/python-shim/src/prefect_compat/control_plane/runs.py#L329-L348),
[map preparation](https://github.com/PPPSDavid/rust-based-prefect/blob/29e751a/python-shim/src/prefect_compat/decorators.py#L593-L610)
and [run detail view](https://github.com/PPPSDavid/rust-based-prefect/blob/29e751a/frontend/src/pages/RunDetailPage.tsx#L175)
inform these cases. I01–I03 were observed in isolation and I04 in a local
flow run. I05–I09 are candidates from code review.

| ID | Input | Target | Phase |
| --- | --- | --- | --- |
| I01 | One logical edge from A to B with three instances each | Emit three instance edges for proven pairwise mapping. Leave instance edges unresolved when pairing is unknown. | Contract, UI |
| I02 | Two independent run records without edges | Keep layout links out of analysis and graph diffs. | UI |
| I03 | 602 instances or a 45 × 45 expansion | Flag view truncation. Compute summaries from the full graph. | UI |
| I04 | `clean.map([])` followed by `clean.submit(1)` | Attribute the only task run to the submit site `n2`. | Runtime, priority |
| I05 | Same-named tasks in exclusive branches or a skipped first call | Leave runs unmatched when name and order are the only evidence. | UI |
| I06 | Pending `unknown_task` without a run record | Retain diagnostics in analysis JSON even if the logical view prunes the node. | Contract, UI |
| I07 | A gate, a subflow and a task share a name | Distinguish them by kind. Confine legacy name prefixes to the compatibility layer. | Contract, Extraction |
| I08 | Two flow runs reuse a `map_index` | Scope attribution to the flow run. Keep the two instances distinct. | UI |
| I09 | An upstream failure leads to `NOT_REACHABLE` | Keep this state local to the run. Preserve static reachability. | UI |

## Airflow

See [dynamic task mapping](https://airflow.apache.org/docs/apache-airflow/stable/authoring-and-scheduling/dynamic-task-mapping.html),
[XComs](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/xcoms.html)
and [DAGs](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/dags.html).

| ID | Input | Target | Phase |
| --- | --- | --- | --- |
| A01 | `expand` over lists of lengths two and three | Count six combinations in unspecified order. Prefect's pairing rule does not apply. | Contract |
| A02 | Pass an `XComArg` versus reading with `xcom_pull` | Preserve the argument dependency. A manual read alone cannot establish scheduler precedence. | Contract |
| A03 | A mapped task group links `A[i]` to `B[i]` | Allow each B instance to depend on its corresponding A without a barrier across all A instances. | Contract |
| A04 | Empty `expand` | Count zero expanded calls. Preserve the site and track the scheduler's `SKIPPED` state separately. | Later |
| A05 | `one_success` versus `all_success` | Keep trigger conditions distinct. Avoid imposing an all-upstreams completion barrier on both. | Contract, Later |
| A06 | `XComArg.zip` with unequal lengths | Use the shortest length by default and the longest with a fill value. | Later |
| A07 | A DAG construction loop creates several `task_id` values | Preserve distinct declarations even when the source location is identical. | Later |

## Dagster

See the upstream implementations of [dynamic outputs](https://github.com/dagster-io/dagster/blob/master/python_modules/dagster/dagster/_core/definitions/output.py)
and [graph composition](https://github.com/dagster-io/dagster/blob/master/python_modules/dagster/dagster/_core/definitions/composition.py).

| ID | Input | Target | Phase |
| --- | --- | --- | --- |
| D01 | One op with two aliases | Keep one definition and two graph invocations with distinct labels. | Contract |
| D02 | A filename-derived `mapping_key` on a `DynamicOutput` | Preserve string keys without coercing them to integer indices. | Later |
| D03 | Dynamic `map` followed by `collect` into one consumer | Separate per-key calls from the single consumer call even when the key count is unknown. | Contract |
| D04 | An op name recurs in nested graphs | Keep the enclosing graph context when identifying invocations. | Later |

## Temporal

See the [Python SDK](https://github.com/temporalio/sdk-python/blob/main/README.md)
and [Continue-As-New](https://docs.temporal.io/workflow-execution/continue-as-new).

| ID | Input | Target | Phase |
| --- | --- | --- | --- |
| T01 | Workflow replay | Replaying history adds no new activity calls to the count. | Contract |
| T02 | An activity retries several times | Count one logical call and track attempts separately. | Contract |
| T03 | Continue-As-New | Keep runs distinct even with the same workflow ID. Leave the cross-run total unknown. | Later |
| T04 | Repeated signals invoke a handler | Preserve the known call site with unknown trigger count. | Later |

## Cross-framework invariants

| ID | Input | Target | Phase |
| --- | --- | --- | --- |
| C01 | One node pair has both data and precedence relations | Keep two relations. Count one endpoint pair for topology. The UI may draw one link. | Contract |
| C02 | Pass the same upstream result as two arguments | Count one upstream. Track parameter bindings separately if needed for lineage. | Contract |
| C03 | One certain task call with an unresolved definition | Keep the call count, set `definition_id` to `null` and treat the resolved definition count as a lower bound. | Contract |
| C04 | Insert a task earlier in the source | Local IDs such as `n1` and `d1` may shift. Avoid using them alone to match versions. | Contract |
| C05 | Analysis exceeds its budget or skips source | Mark the graph incomplete, locate the gap in a diagnostic and return a `null` total. | Contract |
| C06 | Valid entry with no nodes versus missing entry | Return a complete empty graph for the former and an error with `graph: null` for the latter. | Contract |
| C07 | Remove extensions or change UI labels | Preserve all canonical calculations. | Contract |
| C08 | Duplicate IDs, dangling references, negative counts or integers outside JavaScript's safe range | Reject duplicates, invalid references and negative counts. Prevent silent rounding of oversized values. | Contract |
| C09 | Call a helper twice when it contains one task site | Retain both [calling contexts](python-source.md#ordinary-python-helpers) despite the shared location. Report partial analysis if unsupported. | Extraction |

## Python entry selection and imports

See [project analysis](python-source.md#project-analysis) and the
[project tests](../../dagprism/tests/test_project.py) for M01–M22. The
single-string API still treats imports from other files as unresolved.

| ID | Input | Target | Phase |
| --- | --- | --- | --- |
| E01 | One flow without a guard | Select the sole definition. | Extraction |
| E02 | Multiple flows with one direct main call | Select that Python symbol. | Extraction |
| E03 | Two calls in the guard | Require a selector. | Extraction |
| E04 | Conditional call in the guard | Require a selector. | Extraction |
| E05 | Guard calls a wrapper | Do not follow the wrapper. | Extraction |
| E06 | Explicit selector conflicts with guard | Prefer the selector. | Extraction |
| E07 | Dynamic lookup in guard | Require a selector. | Extraction |
| M01 | Absolute import | Resolve under the supplied project root. | Extraction |
| M02 | Imported task alias | Preserve the original definition. | Extraction |
| M03 | Module alias | Resolve qualified calls. | Extraction |
| M04 | Relative import | Respect the containing package. | Extraction |
| M05 | Re-export | Trace explicit bindings only. | Extraction |
| M06 | Circular imports | Stop at the cycle and diagnose unresolved symbols. | Extraction |
| M07 | Missing file | Preserve local facts and flag the gap. | Extraction |
| M08 | Dynamic import | Never execute user code to resolve it. | Extraction |
| M09 | Same symbol in two modules | Keep separate definitions. | Extraction |
| M10 | Same definition via two import paths | Deduplicate only with evidence. | Extraction |
| M11 | Imported helper invokes a task | Expand the helper in its defining module. | Extraction |
| M12 | Nested imported helpers | Record caller files from outermost to innermost. | Extraction |
| M13 | Imported map | Preserve sizes and pairwise evidence. | Extraction |
| M14 | Rebound imported symbol | Honor local shadowing. | Extraction |
| M15 | Imported plain function | Do not create a task node for the function. | Extraction |
| M16 | Unused dependency | Leave unrelated facts complete. | Extraction |
| M17 | Multiple flow modules | Select only a flow defined in the entry file. | Extraction |
| M18 | Wildcard import | Diagnose ambiguous names. | Extraction |
| M19 | Paths outside the import root | Reject traversal and absolute paths. | Extraction |
| M20 | Symlink escape | Reject before reading. | Extraction |
| M21 | Large import graph | Enforce cumulative budgets. | Extraction |
| M22 | Repeated imports | Read and parse a module once. | Extraction |
| M23 | Namespace package | Define explicit search rules. | Later |
| M24 | Runtime path mutation | Avoid guessing dynamic search paths. | Later |
| M25 | Conditional imports | Track alternatives explicitly. | Later |
| M26 | Multiple import roots | Specify precedence and ambiguity rules. | Later |

## Dependency and mapping regressions

These cases extend the Python backlog. The [dependency tests](../../dagprism/tests/test_dependencies.py)
cover source-level edges. The [mapping tests](../../dagprism/tests/test_mapping.py)
cover static sizes and instance correspondence.

| ID | Input | Target | Phase |
| --- | --- | --- | --- |
| E08 | Map a single task's returned iterable | Do not infer its length from invocation count. | Extraction |
| E09 | Shadow the builtin `range` | Do not assume builtin behavior. | Extraction |
| E10 | Mutate an aliased list | Drop uncertain member references and lengths. | Extraction |
| E11 | Pass a future as data and in `wait_for` | Keep both relation kinds. | Extraction |
| E12 | Independent maps of equal length | Do not infer an edge or pairing. | Extraction |
| E13 | Map over a billion elements | Keep the site compact and avoid materialization. | Extraction |
| E14 | Range with zero step | Diagnose invalid range. | Extraction |
| E15 | Second positional argument of `map` | Interpret per adapter. | Extraction |
| E16 | Chain maps over an empty input | Preserve zero across proven mappings. | Extraction |
| E17 | Read a submitted future's result before another submission | Preserve explicit wait. | Extraction |
| E18 | One known and one unknown input length | Do not assume compatibility. | Extraction |
| E19 | Same upstream via several aliases | Deduplicate each relation kind by invocation pair. | Extraction |
| E20 | Prefect `return_state=True` | Do not assume ordinary submitted future semantics. | Extraction |

## Reproductions

These manual observations use IronFlow revision `29e751a`. Run from the repository
root with the locked development environment. They document existing behavior
and give inputs for future regression tests.

### I01–I03 · Expanded view

This probe calls only the projection method. It supplies no evidence of instance
pairing and exercises neither the scheduler nor the UI.

```bash
PYTHONPATH=python-shim/src:dagprism/src uv run --locked python - <<'PY'
from prefect_compat.control_plane.dag import DagMixin

def project(k, linked):
    rows = [
        dict(task_name=n, id=f"{n}{i}", planned_node_id=n, state="COMPLETED")
        for n in "ab" for i in range(k)
    ]
    edges = [{"from": "a", "to": "b"}] if linked else []
    nodes, links = DagMixin()._expanded_dag({"edges": edges}, rows)
    return len(nodes), len(links)

print(project(3, True), project(1, False), project(301, False), project(45, True))
PY
```

The observed `(nodes, edges)` pairs were `(6, 9) (2, 1) (600, 599) (90, 2000)`.
The projection connected every source to every destination for I01 and added
a sequential edge for I02. I03 exposed limits of 600 nodes and 2,000 edges.

### I04 · Empty map followed by a submission

Save this example as `check_empty_map.py` in the repository root so the planner
can inspect the flow source.

```python
from tempfile import TemporaryDirectory

from prefect_compat import InMemoryControlPlane, flow, set_control_plane, task


@task
def clean(x):
    return x


@flow
def demo():
    clean.map([])
    return clean.submit(1).result()


with TemporaryDirectory() as directory:
    plane = InMemoryControlPlane(history_path=directory + "/history.jsonl")
    set_control_plane(plane)
    print(demo())
    run = plane.latest_flow()
    dag = plane.get_flow_run_dag(run.run_id)
    print(dag["source"], [(n["id"], n["label"], n["state"]) for n in dag["nodes"]])
    print([r["planned_node_id"] for r in plane.list_task_runs(run.run_id).items])
```

Run on Linux with the default Cargo target directory.

```bash
cargo build --locked --lib --manifest-path rust-engine/Cargo.toml
PYTHONPATH=python-shim/src:dagprism/src \
  IRONFLOW_RUST_LIB="$PWD/rust-engine/target/debug/libironflow_engine.so" \
  uv run --locked python check_empty_map.py
```

The run printed the following output.

```text
1
forecast [('n1', 'clean-0', 'COMPLETED'), ('n2', 'clean-1', 'PENDING')]
['n1']
```

The result was correct. The forecast attributed the only run to the empty map
and left the submission pending. A runtime fix should cover empty maps, two
same-named map sites, different runners and resume paths.
