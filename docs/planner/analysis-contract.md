# Static analysis report 0.1

This experimental wire version evolves independently of package releases.
[Draft 2020-12 schema](../../dagprism/src/dagprism/contracts/analysis-0.1.schema.json)
checks structure and status constraints. Cross-record invariants such as ID
resolution, binding sizes, acyclic precedence and derived totals are enforced by
the analyzer. Use the [architecture guide](architecture.md) for adapter boundaries.

## Reproduce a report

Run from a checkout after `uv sync --locked --group dev`.

```bash
PYTHONPATH=dagprism/src uv run --locked python - <<'PY'
from dagprism.core.model import Expansion, WorkflowDefinition, WorkflowGraph, WorkflowNode
from dagprism.core.analysis import analyze_graph
from dagprism.contracts.analysis import Source, dumps, to_report

definition = WorkflowDefinition("d1", "clean", "task")
node = WorkflowNode("n1", "clean", "d1", "task", "submitted",
                    "unconditional", Expansion("map", 500))
graph = WorkflowGraph("demo", (definition,), (node,))
print(dumps(to_report(analyze_graph(graph), Source("json", "example"))))
PY
```

This produces one logical node, one resolved definition, no edges and 500
planned task invocations. Change 500 to 0 for an empty map or to `None` for
a partial report with an unknown total. No task runs are created.

## Reading a report

| Field | Interpretation |
| --- | --- |
| `schema_version` | Exact string `0.1`. Consumers should explicitly handle supported versions. |
| `source` | Language, framework, logical filename and entrypoint. Omit private paths by supplying a logical name or null. |
| `status` | `complete` within the modeled subset, `partial` with usable facts and limitations, or `error` without a usable graph. |
| `completeness` | Structure, identity, dependencies, instance binding and cardinality are assessed separately. Each is complete or partial on success. All are unknown on error. |
| `summary` | Counts of resolved task definitions, logical nodes, distinct relations, planned task invocations and nodes with unknown expansion size or repetition count. |
| `graph` | Workflow name, definitions, nodes and edges in deterministic order. |
| `diagnostics` | Machine code, severity, message, directly affected dimensions and nullable node ID and location. Branch on codes and dimensions. Messages may change. |

A valid empty entry point has an empty graph and a zero total. Errors have null
graph and summary. A known task whose definition cannot be resolved keeps its
invocation count. The resolved definition count then covers only known identities.
A gap in structure affects all dimensions. A gap in dependencies also affects
instance binding. A partial cardinality always gives a null total.

## Identities and counts

A definition identifies a declared operation. A node identifies a logical
invocation in the selected graph. Several nodes may share a definition, display
name or source location. IDs are unique within their collection and local to the
report. Never join runs or match revisions by these IDs alone. A null
`definition_id` records an unresolved task or workflow identity. A barrier may
be anonymous. Coordinates are one-based lines and Unicode code point columns.
Project locations also include an optional `file` field relative to the import
root. Single-file analysis omits it. The same convention applies to the
Python extension `call_path`.

A node's expansion describes its size **when reached**. Single means one, map
uses one sequence, zip pairs inputs, and cross_product combines them. Adapters
must check their framework's length rules. Invocation mode records blocking,
submitted, declarative or unknown behavior. Reachability records unconditional,
conditional or unknown control flow under normal execution.

The optional node field `repetitions` counts visits to the site from enclosing
loops, assuming its guards hold. Absence means one visit and `null` means
the number of visits is unknown. The per-visit width stays in
`expansion.cardinality`. A single invocation with three visits still has
width one. Three visits to a map of width two contribute six calls. Consumers
of the experimental 0.1 format should refresh their schema and use the
summary for the entry total. A node with either or both values unknown is
counted once in `unknown_cardinality_nodes`.

The total sums task invocations on one normal pass, excluding barriers, retries,
cache effects, replay and failures. Conditional reachability, opaque subworkflows
or an unknown size prevent an exact total. A conditional map of 500 retains its
known size with a null total. For unmodeled repeated evaluations the adapter must
supply a cardinality diagnostic. Do not multiply nested sizes without evidence.

## Edges and validation

For two sites in one loop body, a binding describes how the instances
correspond within each visit. An outside producer may broadcast to all
visits. Unknown correspondence between different loops remains explicit.
A repeated blocking call can have an exact count with incomplete dependencies.

Data consumption and execution precedence can coexist for one pair of nodes.
They count as two relations. Duplicate relations with identical bindings keep
the earliest known location. Reject conflicting bindings, self-edges and cycles
in precedence. Data alone cannot prove scheduling order or parallelism.

| Binding | Meaning |
| --- | --- |
| direct | One to one |
| pairwise | Corresponding instances of equal-sized groups |
| broadcast | One source shared by the target group |
| collect | One target gathers the source group, which may be empty |
| all_to_all | Each target depends on all sources |
| unknown | No proven correspondence. Do not invent instance edges. |

Adapters should report unsupported loop-carried dependencies with a diagnostic
instead of emitting a self-edge. The core accepts up to 10,000 definitions,
10,000 nodes and 50,000 input edges by default, before deduplication.
Oversized input yields `ANALYSIS_LIMIT_EXCEEDED` and no graph. An adapter that
already has a safe partial graph may instead attach a warning affecting structure.
Invalid graphs yield `INVALID_GRAPH`. Counts use the JSON safe integer range
0 through 2^53 − 1. Overflow of the sum yields `TOTAL_OUT_OF_RANGE` and a null total.

Adapters supply ordered definitions and nodes. The core sorts edges by endpoint
order and kind, and diagnostics by location, code and deterministic tie-breakers.
The serializer sorts keys and excludes timestamps and environment data. Optional
node extensions are namespaced JSON objects. The test suite uses a development-only
schema validator. Run `uv run --locked python -m pytest dagprism/tests`.
