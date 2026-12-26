# Analyze a Python flow from source

From a checkout, use the standard library and the planner source directory.

```bash
PYTHONPATH=static-planner/src python3 - <<'PY'
from static_planner import analyze_flow_source
from static_planner.contracts.analysis import dumps

report = analyze_flow_source("""
from prefect import flow, task

@task(name="normalize")
def clean(value):
    return value.strip()

@flow
def pipeline():
    first = clean.submit(" hello ")
    return clean.submit(first)
""", filename="example.py")
print(dumps(report))
PY
```

Expect one definition, two logical nodes and two planned invocations. The
[report](analysis-contract.md) is partial. Dependency extraction is deferred,
so the empty edge list cannot establish independence. Read the completeness
dimensions before using any counts. A known site with unknown map cardinality
has a null total, even for a literal list in this release.

## Input contract

Pass one module as text. The optional nonblank filename is report metadata.
The adapter never loads that file, follows imports, evaluates decorators or
runs the module. Use the interpreter version appropriate for the source syntax.
It assumes ordinary static imports and bindings. It does not validate that a
module can run or model arbitrary side effects, reflection or monkey patches.

- Default `framework="prefect"` recognizes `from prefect import flow, task` and
  qualified imports such as `import prefect as pf`. Use `framework="ironflow"`
  for `prefect_compat`, including literal gate and deployment reference submissions.
- Supply `entrypoint="pipeline"` to select a module-level Python function by
  symbol. A literal decorator name changes the display label. Without a selector
  use the sole recognized flow. With multiple flows, accept only a single final
  `if __name__ == "__main__": pipeline()` guard with one direct call and no
  nested calls or else branch. This is a planner convenience heuristic.
  Ambiguity produces `AMBIGUOUS_ENTRYPOINT`. No matching definition produces
  `ENTRYPOINT_NOT_FOUND`. Dynamic flow names can produce `UNRESOLVED_FLOW_NAME`.
- The straight-line subset tracks import aliases, simple assignments, local
  shadowing, literal names, simple configured wrappers, nested arguments, direct
  calls, submissions and map sites. Subflows remain opaque. Direct async calls
  have uncertain invocation semantics. IDs are local to one report.
- Unknown helpers, decorators, control flow, complex assignments and calls to
  imported tasks can hide sites. Unsupported constructs can prevent discovery
  or give a partial graph. An unresolved imported callable triggers
  `UNRESOLVED_IMPORT`. A method named `submit` alone provides no task identity.
  Cross-file analysis, runtime observations and reconciliation are deferred.

Pass `limits=AnalysisLimits(...)` from `static_planner` to override defaults.
Source is capped at 1 MiB UTF-8 before parsing. After parsing and before symbol
analysis, the tree is checked against 100,000 AST nodes and depth 100 (root at
one). The graph budget is 10,000 nodes and 50,000 edges. Exceeding a budget
returns `ANALYSIS_LIMIT_EXCEEDED`. These checks cannot bound parser memory or
CPU. Isolate untrusted inputs with external resource limits.
