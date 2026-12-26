# DagPrism

**One workflow. Multiple perspectives.**

Inspect a Prefect or IronFlow workflow before running it. DagPrism reads a single
Python module as text and returns a JSON-compatible report for developers and
coding agents. It needs neither an orchestration server nor a Rust toolchain.

## Install from a checkout

Use Python 3.11 or later. From the repository root, install the local project
into a virtual environment.

```bash
uv venv
uv pip install ./dagprism
```

With an active environment, `python -m pip install ./dagprism` also works.
DagPrism is available from this checkout. There is no PyPI release under this
name yet.

## Inspect two calls to one task

Run this example with the environment's Python interpreter. Prefect does not
need to be installed. The analyzed module is never imported or executed.

```python
from dagprism import analyze_flow_source

source = """
from prefect import flow, task

@task
def clean(value):
    return value.strip()

@flow
def pipeline():
    first = clean.submit(" hello ")
    return clean.submit(first)
"""

report = analyze_flow_source(source, entrypoint="pipeline")
print(report["summary"]["resolved_task_definitions"])  # 1
print(report["summary"]["logical_nodes"])              # 2
print(report["status"])                               # partial
print(report["diagnostics"][0]["code"])               # DEPENDENCIES_NOT_ANALYZED
```

Both calls share a definition and have distinct node IDs. The second consumes
the first result, but this version leaves dependency extraction open. An empty
edge list in a partial report cannot establish that the calls are independent.

## Scope

- Use the default `framework="prefect"` or choose `framework="ironflow"` for
  `prefect_compat` imports. Select an entry point by Python function name.
- Inspect straight-line calls, submissions, map sites and opaque subflows.
  Unresolved imports, dynamic control flow and unknown map sizes can leave
  gaps. Check `completeness` and `diagnostics` before using a count.
- Source analysis produces static facts. Runtime forecasts and observations
  are outside this API. Use process isolation for untrusted input.

See the [source guide](https://github.com/PPPSDavid/rust-based-prefect/blob/main/docs/planner/python-source.md)
and [analysis JSON 0.1](https://github.com/PPPSDavid/rust-based-prefect/blob/main/docs/planner/analysis-contract.md).

## Migrating a checkout

Replace the old distribution `ironflow-static-planner` with the local
`dagprism` project. Change imports from `static_planner` to `dagprism`.
The legacy IronFlow functions `compile_flow_source` and `compile_and_forecast`
remain available under the new import. The old module name has no alias.
