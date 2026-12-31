"""Python adapter. No user imports, evaluation or filesystem lookup."""

import ast

from ..core.model import (
    DIMENSIONS,
    AnalysisLimits,
    Diagnostic,
    Expansion,
    Invocation,
    Location,
    WorkflowDefinition,
    WorkflowGraph,
    WorkflowNode,
)
from .control import CARRIED, MERGED, Control
from .dependencies import Argument, Dependencies, LimitExceeded
from .mapping import Value, range_value
from .project import Project, bounded_tree
from .protocol import ParseResult
from .providers import SourceError, SourceProvider
from .python_helpers import Frames, bind
from .python_symbols import (
    IMPORTED,
    PARAMETER,
    PRINT,
    UNBOUND,
    UNKNOWN,
    Coordinates,
    Function,
    Problem,
    Scope,
    Symbol,
    discover,
    scalar,
)


def _generator(fn: Function) -> bool:
    """Inspect only this function's scope, including nested defaults."""
    stack: list[ast.AST] = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            stack.append(node.args)
            if not isinstance(node, ast.Lambda):
                stack.extend(node.decorator_list)
                if node.returns is not None:
                    stack.append(node.returns)
        elif isinstance(node, ast.ClassDef):
            stack.extend([*node.bases, *node.keywords, *node.decorator_list])
        else:
            stack.extend(ast.iter_child_nodes(node))
    return False


def error(code: str, message: str) -> ParseResult:
    return ParseResult(None, (Diagnostic(code, message, DIMENSIONS, "error"),))


class Body:
    def __init__(self, scope: Scope, limits: AnalysisLimits, frames: Frames):
        self.frames = frames
        self.generators: dict[Function, bool] = {}
        self.active: set[Function] = set()
        self.path: list[Location] = []
        self.paths: list[tuple[str, tuple[Location, ...]]] = []
        self.scope = scope
        self.limits = limits
        self.reach_unknown = False
        self.control = Control(self)
        self.nodes: list[WorkflowNode] = []
        self.definitions: dict[str, WorkflowDefinition] = {}
        self.diagnostics: list[Diagnostic] = []
        self.dependencies = Dependencies(
            scope.module, scope.loc, limits, self.diagnostics
        )

    def warn(self, site: ast.expr | ast.stmt, code: str, message: str) -> None:
        self.diagnostics.append(
            Diagnostic(code, message, ("structure",), location=self.scope.loc(site))
        )

    def direct_invocation(self, call: ast.Call, fn: Function | None) -> Invocation:
        if fn is not None and not self.dependencies.ironflow:
            if fn not in self.generators:
                self.generators[fn] = _generator(fn)
            if self.generators[fn]:
                self.diagnostics.append(
                    Diagnostic(
                        "GENERATOR_INVOCATION",
                        "Calling a generator does not establish consumption or completion.",
                        ("cardinality", "dependencies"),
                        location=self.scope.loc(call),
                    )
                )
                return "unknown"
        if isinstance(fn, ast.AsyncFunctionDef):
            self.diagnostics.append(
                Diagnostic(
                    "ASYNC_INVOCATION",
                    "Completion of an async call is not established.",
                    ("cardinality",),
                    location=self.scope.loc(call),
                )
            )
            return "unknown"
        return "blocking"

    def emit(
        self, call: ast.Call, target: Symbol, operation: str, arguments: list[Argument]
    ) -> Symbol:
        definition = target.definition
        if not definition:
            if target == IMPORTED:
                self.warn(
                    call,
                    "UNRESOLVED_IMPORT",
                    "Imported callable is outside this module.",
                )
            elif target == UNBOUND:
                self.warn(
                    call,
                    "UNBOUND_LOCAL_SYMBOL",
                    "Local callable read before assignment.",
                )
            else:
                self.warn(
                    call, "UNRESOLVED_CALL", "Cannot prove the identity of this call."
                )
            self.dependencies.invalidate()
            return UNKNOWN
        if (
            (
                definition.kind == "barrier"
                or (definition.kind == "workflow" and not target.function)
            )
            and operation != "submit"
        ) or (
            definition.kind == "workflow" and target.function and operation != "direct"
        ):
            self.warn(call, "UNSUPPORTED_INVOCATION", "Unsupported invocation mode.")
            return UNKNOWN
        if len(self.nodes) >= self.limits.max_graph_nodes:
            raise LimitExceeded
        self.definitions[definition.id] = definition
        invocation: Invocation = "submitted"
        if operation == "direct":
            invocation = self.direct_invocation(call, target.function)
        expansion = (
            self.dependencies.map_expansion(
                arguments, self.scope.loc(call), f"n{len(self.nodes) + 1}"
            )
            if operation == "map"
            else Expansion("single", 1)
        )
        self.nodes.append(
            WorkflowNode(
                f"n{len(self.nodes) + 1}",
                definition.name,
                definition.id,
                definition.kind,
                invocation,
                "unknown"
                if self.reach_unknown
                else "conditional"
                if self.control.conditional
                else "unconditional",
                expansion,
                self.scope.loc(call),
                self.control.repetitions,
            )
        )

        if self.path:
            self.paths.append((self.nodes[-1].id, tuple(self.path)))
        return self.dependencies.invocation(self.nodes[-1], arguments, operation)

    def helper(self, call: ast.Call, fn: Function, arguments: list[Argument]) -> Symbol:
        if fn in self.active:
            self.warn(call, "RECURSIVE_HELPER", "Recursive helper expansion stopped.")
        elif (
            not self.frames.supported(fn, len(self.path))
            or (local := self.frames.scope(fn)) is None
        ):
            self.warn(
                call,
                "UNSUPPORTED_HELPER",
                "Expected a supported synchronous helper with fixed parameters and scalar defaults.",
            )
        elif (values := bind(fn, arguments)) is None:
            self.warn(
                call,
                "UNRESOLVED_HELPER_ARGUMENTS",
                "Cannot bind helper arguments statically.",
            )
        else:
            # A factory inside the helper creates a fresh wrapper per call.
            local.context = f"_c{self.frames.calls}"
            # Import depth follows the active caller, independent of cache order.
            local.depth = self.scope.depth + int(local.loc.file != self.scope.loc.file)
            local.names.update(values)
            caller, self.scope = self.scope, local
            self.path.append(caller.loc(call))
            self.dependencies.loc = local.loc
            self.active.add(fn)
            unknown = self.reach_unknown
            barriers = self.dependencies.barriers.copy()
            self.control.charge(len(barriers))
            try:
                result = self.run_body(fn)
                if self.reach_unknown:
                    # A conditional return can bypass the last producer or wait.
                    self.dependencies.barriers = barriers
                    return UNKNOWN
                return result
            finally:
                self.reach_unknown = unknown
                self.active.remove(fn)
                self.path.pop()
                self.scope = caller
                self.dependencies.loc = caller.loc
        self.dependencies.invalidate()
        return UNKNOWN

    def call(self, call: ast.Call) -> Symbol:
        factory = self.scope.factory(call)
        expr = call.func
        op = "direct"
        if isinstance(expr, ast.Attribute) and expr.attr in ("submit", "map", "result"):
            op = expr.attr
            expr = expr.value
        target = self.expression(expr) if factory is None else UNKNOWN
        if factory is not None and isinstance(call.func, ast.Call):
            for keyword in call.func.keywords:
                self.expression(keyword.value)
        arguments = [
            Argument(arg, self.expression(arg), unpacked=isinstance(arg, ast.Starred))
            for arg in call.args
        ]
        arguments.extend(
            Argument(kw.value, self.expression(kw.value), kw.arg, kw.arg is None)
            for kw in call.keywords
        )
        if factory is not None:
            if factory == UNKNOWN:
                self.warn(
                    call, "UNRESOLVED_FACTORY", "Cannot determine wrapper identity."
                )
            return factory
        if (
            op == "direct"
            and target.role == "range_builtin"
            and not call.keywords
            and not any(a.unpacked for a in arguments)
        ):
            return range_value(
                [a.value for a in arguments], self.scope.loc(call), self.diagnostics
            )
        if (
            op == "direct"
            and target.role == "unmapped"
            and len(arguments) == 1
            and not call.keywords
            and not arguments[0].unpacked
        ):
            return Value("unmapped", items=(arguments[0].value,))
        if op == "direct" and target.role == "function" and target.function:
            return self.helper(call, target.function, arguments)
        if op == "result":
            if isinstance(target, Value) and target.role == "future":
                return self.dependencies.result(call, target)
            self.warn(
                call,
                "UNRESOLVED_CALL",
                "Only a known submitted future supports a result wait.",
            )
            return UNKNOWN
        return self.emit(call, target, op, arguments)

    def resolved(self, expr: ast.expr) -> Symbol:
        symbol = self.scope.resolve(expr)
        if symbol is CARRIED or symbol is MERGED:
            self.dependencies.partial(
                expr,
                "LOOP_CARRIED_DEPENDENCY" if symbol is CARRIED else "UNRESOLVED_JOIN",
                "Cannot prove a unique producer across control paths.",
            )
            return UNKNOWN
        if isinstance(symbol, Problem):
            self.diagnostics.append(
                Diagnostic(
                    symbol.code,
                    "Cannot resolve the imported symbol within this project.",
                    ("structure",),
                    location=symbol.site,
                )
            )
        return symbol

    def expression(self, expr: ast.expr) -> Symbol:
        if isinstance(expr, ast.Call):
            return self.call(expr)
        if isinstance(expr, ast.Attribute):
            base = self.expression(expr.value)
            if isinstance(base, Value):
                self.dependencies.partial(
                    expr,
                    "UNRESOLVED_INPUT",
                    "Cannot trace an attribute of a task value.",
                )
            return self.resolved(expr)
        constant = scalar(expr)
        if constant is not None:
            return constant
        if isinstance(expr, ast.Name):
            return self.resolved(expr)
        if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
            return self.dependencies.container(
                [self.expression(item) for item in expr.elts],
                mutable=isinstance(expr, ast.List),
                sized=not isinstance(expr, ast.Set)
                and not any(isinstance(item, ast.Starred) for item in expr.elts),
            )
        if isinstance(expr, ast.Dict):
            items = []
            keys = set()
            certain = True
            for key, value in zip(expr.keys, expr.values, strict=True):
                if key:
                    self.expression(key)
                if not isinstance(key, ast.Constant) or key.value in keys:
                    certain = False
                else:
                    keys.add(key.value)
                items.append(self.expression(value))
            if certain:
                return self.dependencies.container(items, dictionary=True)
            self.dependencies.partial(
                expr, "UNRESOLVED_INPUT", "Cannot prove dictionary membership."
            )
        elif isinstance(expr, (ast.Await, ast.Starred)):
            value = self.expression(expr.value)
            if isinstance(expr, ast.Await):
                return value
            self.dependencies.partial(
                expr, "UNRESOLVED_ARGUMENTS", "Cannot resolve starred inputs."
            )
        elif isinstance(expr, (ast.BinOp, ast.UnaryOp, ast.Subscript, ast.Slice)):
            for child in ast.iter_child_nodes(expr):
                if isinstance(child, ast.expr) and isinstance(
                    self.expression(child), Value
                ):
                    self.dependencies.partial(
                        expr,
                        "UNRESOLVED_INPUT",
                        "Cannot trace a transformed task value.",
                    )
        else:
            self.scope.invalidate(expr)
            self.dependencies.invalidate()
            self.warn(
                expr,
                "UNSUPPORTED_EXPRESSION",
                "Expression may hide calls or conditional evaluation.",
            )
        return UNKNOWN

    def simple_print(self, expr: ast.expr) -> bool:
        """Only standalone, unshadowed greetings without calls or format specs."""
        if not (
            isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.Name)
            and expr.func.id == "print"
            and self.scope.names.get("print") is PRINT
            and len(expr.args) == 1
            and not expr.keywords
        ):
            return False
        arg = expr.args[0]
        if isinstance(arg, ast.Constant):
            return isinstance(arg.value, str)
        return isinstance(arg, ast.JoinedStr) and all(
            isinstance(part, ast.Constant)
            or (
                isinstance(part, ast.FormattedValue)
                and part.format_spec is None
                and part.conversion == -1
                and isinstance(part.value, ast.Name)
                and self.scope.names.get(part.value.id) is PARAMETER
            )
            for part in arg.values
        )

    def statement(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.ImportFrom, ast.Import)):
            self.scope.bind_import(stmt)
        elif isinstance(stmt, ast.Expr):
            if not self.simple_print(stmt.value):
                self.expression(stmt.value)
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            if stmt.value is None:
                if isinstance(stmt, ast.AnnAssign) and not isinstance(
                    stmt.target, ast.Name
                ):
                    self.warn(
                        stmt,
                        "UNSUPPORTED_ASSIGNMENT",
                        "Annotation target may contain calls.",
                    )
                    self.dependencies.invalidate()
                return
            symbol = self.expression(stmt.value)
            for t in stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]:
                if isinstance(t, ast.Name):
                    self.scope.names[t.id] = symbol
                else:
                    self.warn(
                        t,
                        "UNSUPPORTED_ASSIGNMENT",
                        "Complex assignment may change bindings.",
                    )
                    self.scope.invalidate(t)
                    self.dependencies.invalidate()
        elif not isinstance(stmt, ast.Pass):
            self.warn(
                stmt,
                "UNSUPPORTED_CONTROL_FLOW",
                "Statement outside straight-line analysis.",
            )
            self.scope.invalidate(stmt)
            self.dependencies.invalidate()
            self.reach_unknown = True

    def run_body(self, fn: Function) -> Symbol:
        result = self.control.block(fn.body)
        return result if result is not None else UNKNOWN

    def extract(self, fn: Function, name: str) -> ParseResult:
        self.run_body(fn)
        if self.scope.project:
            for site in self.scope.project.wildcards:
                self.diagnostics.append(
                    Diagnostic(
                        "WILDCARD_IMPORT",
                        "Wildcard import can obscure bindings.",
                        ("structure",),
                        location=site,
                    )
                )
        graph = WorkflowGraph(
            name,
            tuple(self.definitions.values()),
            tuple(self.nodes),
            self.dependencies.resolved_edges(),
        )
        return ParseResult(graph, tuple(self.diagnostics), fn.name, tuple(self.paths))


class PythonAdapter:
    def __init__(self, framework: str):
        self.framework = framework

    def parse(
        self, source: str, *, entrypoint: str | None, limits: AnalysisLimits
    ) -> ParseResult:
        return self._parse(source, None, None, entrypoint, limits)

    def parse_project(
        self,
        provider: SourceProvider,
        entry_file: str,
        entrypoint: str | None,
        limits: AnalysisLimits,
    ) -> ParseResult:
        return self._parse("", provider, entry_file, entrypoint, limits)

    def _parse(
        self,
        source: str,
        provider: SourceProvider | None,
        entry_file: str | None,
        entrypoint: str | None,
        limits: AnalysisLimits,
    ) -> ParseResult:
        module = {"prefect": "prefect", "ironflow": "prefect_compat"}.get(
            self.framework
        )
        if module is None:
            return error("UNSUPPORTED_FRAMEWORK", "Choose prefect or ironflow.")
        try:
            if provider is not None and entry_file is not None:
                project = Project(provider, module, limits)
                flows, guard = project.load(entry_file, 0)
                project.check_framework()
                if not flows and project.wildcards:
                    return error(
                        "WILDCARD_IMPORT",
                        "Wildcard imports obscure entry point selection.",
                    )
                frames = project.frames
            else:
                tree, _ = bounded_tree(source, limits)
                scope = Scope(module, Coordinates(source))
                flows, guard = discover(tree, scope)
                frames = Frames(limits)
                frames.register(source, tree, scope)
            if entrypoint is None and len(flows) > 1:
                if guard not in flows:
                    return error(
                        "AMBIGUOUS_ENTRYPOINT",
                        "Specify a flow by Python function name.",
                    )
                entrypoint = guard
            if entrypoint is None and len(flows) == 1:
                entrypoint = next(iter(flows))
            selected = flows.get(entrypoint or "")
            if selected and selected.role == "dynamic_flow":
                return error(
                    "UNRESOLVED_FLOW_NAME",
                    "Flow display name must be statically known.",
                )
            if not selected or not selected.function or not selected.definition:
                return error(
                    "ENTRYPOINT_NOT_FOUND", "No matching module-level flow definition."
                )
            fn = selected.function
            local = frames.scope(fn)
            if local is None:
                return error("UNSUPPORTED_SCOPE", "Cannot resolve function scope.")
            return Body(local, limits, frames).extract(fn, selected.definition.name)
        except SourceError as exc:
            return error(exc.code, "Cannot read or parse the project entry file.")
        except (LimitExceeded, RecursionError):
            return error(
                "ANALYSIS_LIMIT_EXCEEDED",
                "Source, syntax tree or graph exceeds analysis limits.",
            )
        except (SyntaxError, ValueError, OverflowError):
            return error("SYNTAX_ERROR", "Cannot parse Python source.")
