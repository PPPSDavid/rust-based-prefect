# DagPrism architecture

The experimental [analysis contract](analysis-contract.md) describes one entry
point without importing user code, calling an orchestration engine or allocating
one node per mapped task. A developer can construct a graph directly. A source
adapter is responsible for extracting equivalent facts from its own language.

```text
adapter.parse(source, entrypoint, limits)
  → ParseResult(graph, diagnostics)
  → analyze_graph(graph, diagnostics, limits)
  → AnalysisResult
  → to_report(result, source, extensions)
  → JSON 0.1
```

This path accepts [Python source, snapshots and local projects](python-source.md), hand-built IR and a [test JSON adapter](../../dagprism/tests/test_adapter_protocol.py).
Project analysis resolves symbols through an explicit source provider before
emitting the same IR. Module caches live for one analysis. Python import
rules stay in the adapter. The core receives optional logical file coordinates.

The existing Python compiler still returns its [legacy manifest and forecast](../concepts/dag-and-forecast.md).
The new path does not reinterpret those forecasts as verified analysis.
The legacy compiler is in maintenance mode until runtime parity is tested.

## Optional evidence layers (future)

The standalone result ends at static JSON today. A later agent or human view
could combine three distinct records, each with its own evidence.

```text
Python source → adapter → IR → analysis → static report ─────────┐
                                       + parameters/context    │
                                       + observations as of t  │
                                         → forecast(t) ────────┤
Runtime API → runtime adapter → observed runs and attempts ─────┤
                                                               ↓
                                          optional reconciliation
                                                               ↓
                                            human / JSON / MCP
```

Preserve the static snapshot and the time of each forecast. Keep runtime
observations separate even when the run has finished. Show unmatched and
ambiguous observations explicitly. Repeated calls can share a definition and
mapped sites can have many runs. Names and static node IDs alone cannot establish
a match. An engine-specific manifest projection belongs to the runtime integration
and may need its own context. It is independent of static JSON.

## Boundaries

- **Adapters** implement the internal [protocol](../../dagprism/src/dagprism/adapters/protocol.py).
  Resolve symbols, invocation modes, expansion strategies and execution constraints here.
  Emit definitions and nodes in stable traversal order. Supply diagnostics for anything
  omitted or approximated, including unresolved control flow. Never guess that a
  framework's method spelling uniquely identifies an operation.
- **Core** validates frozen [IR values](../../dagprism/src/dagprism/core/model.py),
  normalizes relations and computes summaries. It consumes neither runtime objects
  nor framework metadata. A new adapter can provide these values without changing
  core code. If a rule cannot be expressed, record the affected dimensions.
- **Projection** writes an explicit wire representation. Supply optional display
  metadata by node ID and namespace here. Removing it must preserve every analysis
  conclusion. Human renderers can use native terms such as flow, DAG or job.
- **Runtime evidence** stays outside this path. A future runtime adapter could emit
  observations for optional reconciliation. Run IDs, attempts, timing, UI layout
  and truncated views cannot serve as proof of static dependencies.

The analyzer checks graph sizes before traversal. Adapters must enforce limits while
building the graph, including any budget for parsing and cumulative loop expansion.
This contract alone provides no sandbox for untrusted source.

## Design references

[Workflow Patterns](https://doi.org/10.1023/A:1022883727209) motivates distinguishing
synchronization from multiple instances. [CWL scatter](https://www.commonwl.org/v1.2/Workflow.html#ScatterFeatureRequirement)
illustrates why a pairwise expansion and a Cartesian product have different counts.
[W3C PROV-DM](https://www.w3.org/TR/prov-dm/) separates activities from the data
they consume. We borrow these distinctions without claiming conformance.

The [semantic case backlog](semantic-cases.md) separates representation tests from
source extraction and runtime comparisons. Keep those evidence levels separate in
future compatibility matrices.
