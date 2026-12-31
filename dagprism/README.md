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

## Analyze a file from the terminal

Activate the environment (`source .venv/bin/activate` on POSIX) or invoke its
`dagprism` executable directly. Save this as `pipeline.py` in a working directory.

```python
from prefect import flow, task

@task
def clean(value):
    return value.strip()

@flow
def pipeline():
    first = clean.submit(" hello ")
    return clean.submit(first)
```

Run `dagprism analyze pipeline.py` to inspect the graph without installing Prefect.

```text
pipeline  [prefect]  complete
Task definitions: 1 | nodes: 2 | edges: 1 | planned task invocations: 2
  n1 clean  submitted  pipeline.py:9:13
  n2 clean  submitted  pipeline.py:10:12
  n1 -> n2  data (direct)
```

The node IDs distinguish the two calls. Locations use one-based lines and
columns. A map shows its width in brackets. Repeated sites show their visit
count. A question mark means the analyzer cannot prove a count.

```bash
dagprism analyze pipeline.py --entrypoint pipeline --format json > plan.json
dagprism analyze - --strict --format json < pipeline.py
dagprism analyze flows/main.py --project-root ./src
dagprism analyze my_ironflow.py --framework ironflow
```

- The default adapter is Prefect. Use the Python function name for
  `--entrypoint` when a module contains multiple flows.
- File and stdin modes analyze one UTF-8 module (without BOM, up to 1 MiB). A file
  contributes only its basename to the report. Stdin uses a null filename.
- Only `--project-root` follows local imports. The example reads
  `./src/flows/main.py` within the supplied import root. Use a canonical
  root-relative path with forward slashes. This requires POSIX directory
  descriptors and no-follow support. Stdin cannot be combined with a root.
- The installed command and `python -P -m dagprism` use the same CLI.
  Use a trusted environment. The analyzer never imports the target flow.

### Automation

Use `--format json` for one UTF-8 report on stdout, matching the Python
API's 0.1 contract. Check `status`, `completeness` and `diagnostics` before
using counts. A null total is unknown. A zero total is known.

| Result | Default exit | With `--strict` |
| --- | ---: | ---: |
| Complete | 0 | 0 |
| Partial, with usable facts | 0 | 1 |
| Analysis or input error, with report | 2 | 2 |
| Invalid command arguments, usage on stderr and no report | 2 | 2 |

## Inspect two calls to one task in Python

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

## Standalone distribution

DagPrism uses the Python standard library at runtime. It ships under Apache-2.0.
Build and test the distribution from the repository root with Python 3.11+
and uv installed.

```sh
python dagprism/check_distribution.py
```

This builds a source archive, builds a wheel from that archive and installs it
without dependencies in a temporary environment. It checks the packaged license
and schema, the console and module entry points, and the legacy forecast import.
Build tools may require network access. No artifacts are published.

### Compatibility and releases

Use the `analyze_flow_*` APIs for static analysis. The older `compile_flow_source`
and `compile_and_forecast` exports still load on demand for callers such as the
IronFlow runtime forecast adapter. They produce the legacy graph or forecast
rather than the static analysis contract. Keep these imports until the runtime
adapter and forecast script have migrated and installed-package parity is tested.

The checkout shares the repository VERSION and version check. A package build
does not imply a PyPI release. Before a standalone release, verify ownership
of the distribution name, review the version, validate both archives and
configure a dedicated release path. The IronFlow shim publisher targets
another distribution.
