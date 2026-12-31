# Analyze a Python flow from source

From a checkout, use the standard library and the planner source directory.

```bash
PYTHONPATH=dagprism/src python3 - <<'PY'
from dagprism import analyze_flow_source
from dagprism.contracts.analysis import dumps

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

The [report](analysis-contract.md) is complete for this example. It contains
one definition, two planned invocations and one data edge from `n1` to `n2`.
The edge location points to the consuming argument. Read `completeness` before
interpreting a missing edge or a count.

## Ordinary Python helpers

A plain function contributes no task node. DagPrism follows direct calls to
undecorated, synchronous module-level helpers in the supplied source. For example,
replace the flow in the example above with the following code.

```python
def stage(x):
    return clean.submit(x)

@flow
def pipeline():
    first = stage(" hello ")
    return stage(first)
```

The graph still contains one task definition and two submissions linked by a
data edge. Both nodes point to the same line inside `stage`. To distinguish
the two calls, inspect `node["extensions"]["python"]["call_path"]`. This list
contains the helper call sites from outermost to innermost, using one-based
line and column coordinates. Direct flow nodes omit this extension.

Helpers can call other helpers. Each call has fresh local bindings and uses
module globals. Arguments and return values carry known task identities,
future references and sequence sizes across the call. The analyzer follows
simple aliases, fixed positional and keyword parameters, scalar literal
defaults and the bounded control flow described below. It never runs
the helper. A plain function with a method named `submit` or `map` still
requires evidence of a task wrapper.

| Diagnostic | What the analyzer could not establish |
| --- | --- |
| `UNSUPPORTED_HELPER` | A supported synchronous body and signature. Generators, variadic parameters and non-scalar defaults are opaque. |
| `UNRESOLVED_HELPER_ARGUMENTS` | A unique binding of actual arguments to parameters, including calls with unpacking. |
| `RECURSIVE_HELPER` | The number of calls through a direct or indirect recursive path. Expansion stops at re-entry. |

These gaps leave the report partial with an unknown total. Calls already
discovered remain visible. The same expression limits apply inside a helper,
including loss of provenance through arbitrary transformations.

## Bounded control flow

A boolean literal, a tracked boolean alias or a supported helper argument
can select one `if` arm, including simple `not` guards. The adapter skips
dead arms. For an unknown guard it visits each arm once in isolation,
marks the possible calls `conditional` and keeps the entry total unknown.
A later unconditional call need not be conditional itself. The graph
does not encode guard predicates or probabilities. Do not sum alternative
arms. Branch-local assignments and waits cannot establish a unique
producer or a guaranteed barrier after the join.

The adapter counts `for name in sequence` over known lists, tuples and
builtin integer ranges. It analyzes the body once and multiplies nested
trip counts without allocating a node per iteration. Empty loops emit
no body nodes. A loop iteration variable generally has no known literal
value, so a size computed from it can stay unknown.

| Source inside a flow | What the report establishes |
| --- | --- |
| `if flag: clean.map(range(500))` | A conditional map of width 500, unknown total |
| `for i in range(3): clean.map([i, i])` | One site, three visits, width two, six calls |
| `for item in items: clean.submit(item)` | One site with unknown repetitions for an unknown input length |
| `for i in range(3): x = clean.submit(x)` | Three calls, partial dependencies and no invented self-edge |
| `for i in range(3): clean(i)` | Three calls, partial ordering between repeated blocking invocations |

`LOOP_CARRIED_DEPENDENCY` identifies an unresolved dependency across
iterations. `UNRESOLVED_JOIN` marks a read without a proven unique binding.
For Prefect, a fresh `pages = []` immediately followed by a constant
`range` loop containing only `pages.append(fetch.submit(i))` can feed a
single downstream submission through a `collect` edge. The task must be a
resolved name and arguments must be literals or the loop index. The analyzer
stores one representative future regardless of the number of visits. An empty
range contributes no producer. Aliasing before the loop, reading the growing
list and other writes fall outside this rule.

Possible mutations can invalidate counts (`LOOP_MUTATION`). Early exits,
`while`, `for ... else`, destructuring targets, `break` and `continue` can
leave the graph partial. No arbitrary Python condition or iterator runs.
The adapter separately budgets repeated sequence scans and saved branch
state using the sum of the AST node and edge limits.

## Logical dependencies

Edges connect call sites in the selected flow. The Python adapter tracks
assignments and aliases in evaluation order. Rebinding a name leaves earlier
aliases intact. The two edge kinds answer different questions.

| Source fragment | Relationship |
| --- | --- |
| `x = a.submit()` followed by `b.submit(x, x)` | One data edge after deduplication |
| `b.submit(a.submit())` | Data from the inner invocation to the outer one |
| `b.submit(x, wait_for=[x])` with a known submitted future | Data and precedence between the same pair |
| `a()` followed by `b.submit()` for synchronous tasks | Precedence from the completed call |
| `a.submit()` followed by `b.submit()` | No ordering inferred from source order |
| `a.submit().result()` followed by `b.submit()` | Precedence from the explicitly waited task |
| `xs = a.map(items)` followed by `b.map(xs)` | Pairwise data, even with unknown size |

A blocking call orders every subsequent submission until another blocking
call carries that ordering transitively. A no-argument `.result()` on a
known submitted future adds a wait and preserves the result's origin.
Timeouts and unknown receivers cannot establish that guarantee. This is a
graph of source-level constraints. Incidental scheduling, concurrency limits
and task runner capacity are outside the model.

Prefect input tracking follows list and tuple elements and values of simple
dictionaries with distinct constant keys. Prefect `wait_for` constrains the
target. IronFlow `submit` waits on the coordinator, so a proven wait also
orders later submissions. IronFlow resolves top-level futures and iterates
one level for mapped inputs and waits. A nested future in a regular IronFlow
argument does not establish automatic resolution. The second positional
argument of IronFlow `map(values, wait_for=None)` is a wait. In Prefect the
second positional argument is a task input.

## Map counts and bindings

Each map stays one logical node. For example, `a = clean.map(range(3))`
followed by `save.map(a)` describes six invocations and one pairwise edge.
The analyzer counts list and tuple literals, integer ranges with an unshadowed
builtin and results of prior maps. It follows simple aliases. An empty map
has cardinality `0`. A flow input or an iterable returned by an ordinary
task has unknown length (`null`). A possible mutation can invalidate a count.

Prefect maps multiple known iterables positionally (`zip`). Different known
lengths produce `MAP_LENGTH_MISMATCH` and an unknown count. Scalar constants
and explicit Prefect `unmapped(...)` inputs are excluded from the length
check. An unknown input may be iterable, so a known sibling length alone
cannot establish the count. IronFlow maps only its values argument.

| Relationship | Binding |
| --- | --- |
| A mapped result feeds the next map by index | `pairwise` |
| One consumer takes a whole mapped group where supported | `collect` |
| Every instance waits for one producer or shares its value | `broadcast` |
| Every instance waits for or shares the whole upstream group | `all_to_all` |
| One future appears in a mapped list at an unspecified position in the graph | `unknown` |

Equal lengths alone imply no relationship. Counts use integer arithmetic
without expanding ranges. A mapped size above the JSON safe integer limit
produces `CARDINALITY_OUT_OF_RANGE`.

Uncertain waits, unsupported call options,
unpacking, transformed task values and possible collection mutations can
make dependency analysis partial. Known task counts survive dependency-only
gaps. The adapter neither evaluates user expressions nor validates every
task signature.

## Project analysis

Choose one import root and a project-relative entry file. For a repository
with packages under `src/`, supply that directory as the root.

```python
from dagprism import analyze_flow_project

report = analyze_flow_project(
    project_root="./src",
    entry_file="flows/pipeline.py",
    entrypoint="pipeline",
    framework="prefect",
)
```

For IDE buffers and agents, use
`analyze_flow_sources({"flows/pipeline.py": text, ...}, entry_file="flows/pipeline.py")`.
Keys are canonical relative paths with forward slashes. Include the
`__init__.py` files for regular packages. The [package example](../../dagprism/README.md)
uses a complete in-memory snapshot. Both APIs select a flow defined in the
entry file. An imported flow does not become a candidate.

The resolver follows absolute and package-relative imports, aliases, dotted
module imports and explicit re-exports. Each referenced module is parsed at
most once per analysis. A helper uses the globals of its defining module.
A task reached through two explicit aliases keeps one identity. Equally
named tasks in different files have distinct identities. Inspect the logical
`file` on definitions, nodes, edges, diagnostics and helper call sites.

An unused third-party import, including one only used in a task body, need
not resolve. A missing symbol used in a flow gives `UNRESOLVED_IMPORT`.
A cycle encountered while resolving a binding gives `CIRCULAR_IMPORT`.
These gaps leave local facts visible with an unknown total. A wildcard
import can obscure even the entry decorator (`WILDCARD_IMPORT`). A local
module named after the selected framework gives `SHADOWED_FRAMEWORK`.
Dynamic imports are never executed. Namespace packages, conditional
imports, environment search paths, multiple roots and arbitrary module
initialization effects are outside the supported model.

Local analysis reads UTF-8 regular Python files under a trusted root using
POSIX directory descriptors and no-follow opens. Symlinks, absolute paths
and traversal are rejected (`UNSAFE_SOURCE_PATH`). On platforms without
the required operations use the snapshot API. Unreadable files and
unsupported filesystem operations give `SOURCE_READ_ERROR`. No directory
scan or installed Python package lookup is performed.

The default project budgets are 100 modules including the entry file
(`max_modules`), import depth 20 (`max_import_depth`, also caps dotted
path components), and 8 MiB total UTF-8 source (`max_total_source_bytes`).
The per-file cap remains 1 MiB. The AST node budget is shared across files.
Exceeding a budget returns an error with no graph.

## Input contract

For `analyze_flow_source`, pass one module as text. The optional nonblank filename is report metadata.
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
- The Python adapter tracks import aliases, simple assignments, local
  shadowing, literal names, simple configured wrappers, nested arguments, direct
  calls, submissions and map sites. Subflows remain opaque. Direct async calls
  have uncertain invocation semantics. IDs are local to one report.
  Prefect generator tasks and subflows called directly produce
  `GENERATOR_INVOCATION`. The call site alone cannot establish when or
  whether the generator runs. No completion barrier is inferred.
  This includes async generators and `yield from`.
- Unknown helpers, decorators, control flow, complex assignments and calls to
  unresolved imports can hide sites. Unsupported constructs can prevent discovery
  or give a partial graph. An unresolved imported callable triggers
  `UNRESOLVED_IMPORT`. A method named `submit` alone provides no task identity.
  Runtime observations and reconciliation are deferred.

Pass `limits=AnalysisLimits(...)` from `dagprism` to override defaults.
Source is capped at 1 MiB UTF-8 before parsing. After parsing and before symbol
analysis, the tree is checked against 100,000 AST nodes and depth 100 (root at
one). Helper expansion has a separate cumulative budget of `max_ast_nodes`,
charging each visited function tree again on each call, even when it emits no
tasks. Nested helper calls are capped by `max_ast_depth`. The graph budget is 10,000 nodes and 50,000 edges. Exceeding a budget
returns `ANALYSIS_LIMIT_EXCEEDED`. Candidate edges count before normalization.
The adapter also bounds reference traversal by the sum of the AST node and
edge limits, so reusing large collections cannot cause unbounded analysis. These checks cannot bound parser memory or
CPU. Isolate untrusted inputs with external resource limits.
