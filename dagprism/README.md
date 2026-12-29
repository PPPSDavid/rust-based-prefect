# DagPrism

**One workflow. Multiple perspectives.**

Inspect a Prefect or IronFlow workflow before running it. DagPrism reads Python
source from a string, a snapshot or a local project and returns a JSON-compatible report for developers and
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
print(report["status"])                               # complete
edge, = report["graph"]["edges"]
print(edge["from"], edge["to"], edge["kind"])          # n1 n2 data
```

Both calls share a definition and have distinct node IDs. The second consumes
the first result, so the graph contains one data edge. Adding
`wait_for=[first]` to the second submission also records a precedence edge.
Two submissions without a dependency carry no guarantee of parallel execution.

## Count work before running it

```python
from dagprism import analyze_flow_source

report = analyze_flow_source("""
from prefect import flow, task

@task
def double(x):
    return x * 2

@flow
def pipeline():
    first = double.map(range(1_000_000))
    double.map(first)
""")
assert report["summary"]["planned_task_invocations"] == 2_000_000
assert report["summary"]["logical_nodes"] == 2
assert report["graph"]["edges"][0]["binding"] == "pairwise"
```

Each second-stage call consumes the corresponding first-stage result.
Replacing the range with a flow parameter of unknown length keeps the
pairwise relationship and leaves the total unknown.

## Follow imports without running the project

```python
from dagprism import analyze_flow_sources

report = analyze_flow_sources(
    {
        "tasks.py": "from prefect import task\n@task\ndef clean(x): return x",
        "helpers.py": "from tasks import clean\ndef stage(xs): return clean.map(xs)",
        "main.py": "from prefect import flow\nfrom helpers import stage\n@flow\ndef run(): return stage([1, 2, 3])",
    },
    entry_file="main.py",
)
assert report["summary"]["planned_task_invocations"] == 3
assert report["graph"]["definitions"][0]["location"]["file"] == "tasks.py"
assert report["graph"]["nodes"][0]["location"]["file"] == "helpers.py"
```

For a local checkout, use
`dagprism.analyze_flow_project("./src", entry_file="main.py")` with the
Python import root. Local reads require POSIX directory descriptors and
no-follow support. The snapshot API works without filesystem access.

## Count repeated maps

```python
from dagprism import analyze_flow_source

report = analyze_flow_source("""
from prefect import flow, task

@task
def clean(x):
    return x.strip()

@flow
def pipeline():
    for batch in range(3):
        clean.map(["a", "b"])
""")
node, = report["graph"]["nodes"]
assert node["repetitions"] == 3
assert node["expansion"]["cardinality"] == 2
assert report["summary"]["planned_task_invocations"] == 6
```

The loop stays compact even for very large integer ranges. If a runtime
flag guards the map, its width remains two and the total becomes unknown.
Read `reachability` and `completeness` before using a count.

## Scope

- Use the default `framework="prefect"` or choose `framework="ironflow"` for
  `prefect_compat` imports. Select an entry point by Python function name.
- Inspect calls, submissions, map sites, bounded loops and conditional branches.
  Subflows stay opaque.
  Follow synchronous Python helpers and inspect the call path for
  each task they invoke. Helpers themselves contribute no task nodes.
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
