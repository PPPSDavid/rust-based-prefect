# Query a static report

Use the smallest view that contains the evidence your question needs. For a
local file with a flow called `pipeline`, start with its invocation count.

```bash
dagprism analyze pipeline.py --entrypoint pipeline --view summary
```

For example, a complete two-call workflow yields

```json
{"codes":[],"gaps":{},"invocations":2,"status":"complete","view":"summary"}
```

All four views are experimental JSON projections of the
[static analysis report](analysis-contract.md). Omit `--view` for the original
text output or use `--format json` alone for the full 0.1 report. A view implies
JSON and accepts explicit `--format json`. Each CLI invocation analyzes the input
again. In Python, query the same snapshot repeatedly.

```python
from dagprism import analyze_flow_source, project_report

report = analyze_flow_source("""
from prefect import flow, task
@task
def clean(x): return x
@flow
def pipeline():
    return clean.submit(clean.submit(1))
""")
counts = project_report(report, "summary")
graph = project_report(report, "graph")
sites = [dict(zip(graph["node_fields"], row, strict=True)) for row in graph["nodes"]]
assert counts["invocations"] == 2
assert sites[0]["definition_id"] == sites[1]["definition_id"]
nearby = project_report(report, "dependencies", node=sites[1]["id"])
print(nearby["edges"])  # [['n1', 'n2', 'data', 'direct']]
```

## Choose a view

| Question | CLI option | Additional evidence |
| --- | --- | --- |
| How many tasks are planned? | `--view summary` | Only the shared fields below |
| Which calls share a definition? | `--view graph` | All logical sites and typed edges |
| What directly feeds or follows this site? | `--view dependencies --node n2` | The selected site, its neighbors and edges touching it, in report order |
| Why is analysis incomplete? | `--view diagnostics` | All original diagnostics with severity, location, affected dimensions and node IDs when available |

Every view names its `view` and carries these **whole-flow** facts, even for a
single node query.

- `status` retains the analysis result. `gaps` maps every incomplete dimension
  to `partial` or `unknown`. Omitted dimensions are complete.
- `invocations` is the original planned task total. Zero is exact and null
  means unknown. A known count can coexist with incomplete dependencies.
- `codes` contains sorted, deduplicated diagnostic codes. These include
  limitations outside the selected neighborhood that can affect the result.

Read `nodes` and `edges` as rows using their respective `node_fields` and
`edge_fields`. A site ID distinguishes repeated calls to one definition.
IDs apply only to this report. A null definition ID remains unresolved.
Expansion cardinality describes a single visit when reached. Repetitions
default to one and can be unknown. Edge direction is upstream to downstream.
A pair can have both data and precedence edges. A dependency view includes
the selected `node` ID and its immediate incoming and outgoing relations.
It does not compute transitive reachability. Check `gaps` before treating
missing edges as evidence of independence.

For source locations, helper call paths, definition metadata and the complete
schema, use the full report. Compact views may carry overhead on tiny graphs.
Measure the full interaction including follow-up queries when evaluating cost.

## Failures

Partial reports exit 0 by default or 1 with `--strict`. Analysis failures exit
2 and preserve the error status and codes. Graph and dependencies views then
return null nodes and edges because no graph exists. An empty successful graph
has empty arrays. Choose an existing site ID from the graph view when requesting
dependencies. An unknown ID on a usable graph, invalid option combination or
unsupported view raises `ValueError` in the SDK. The CLI reports usage errors on
stderr, emits no JSON and exits 2.
