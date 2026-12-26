"""Single-file Python adapter. No user imports, evaluation or filesystem lookup."""

import ast
import symtable

from ..core.model import (
    DIMENSIONS,
    AnalysisLimits,
    Diagnostic,
    Expansion,
    Invocation,
    WorkflowDefinition,
    WorkflowGraph,
    WorkflowNode,
)
from .protocol import ParseResult
from .python_symbols import (
    IMPORTED,
    UNBOUND,
    UNKNOWN,
    Coordinates,
    Function,
    Scope,
    Symbol,
    discover,
)


class LimitExceeded(Exception):
    pass


def bounded_tree(source: str, limits: AnalysisLimits) -> ast.Module:
    if (
        len(source) > limits.max_source_bytes
        or len(source.encode()) > limits.max_source_bytes
    ):
        raise LimitExceeded
    tree = ast.parse(source)
    stack: list[tuple[ast.AST, int]] = [(tree, 1)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > limits.max_ast_depth or count > limits.max_ast_nodes:
            raise LimitExceeded
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return tree


def error(code: str, message: str) -> ParseResult:
    return ParseResult(None, (Diagnostic(code, message, DIMENSIONS, "error"),))


class Body:
    def __init__(self, scope: Scope, limits: AnalysisLimits):
        self.scope = scope
        self.limits = limits
        self.reach_unknown = False
        self.explicit_dependencies = False
        self.nodes: list[WorkflowNode] = []
        self.definitions: dict[str, WorkflowDefinition] = {}
        self.diagnostics: list[Diagnostic] = []

    def warn(self, site: ast.expr | ast.stmt, code: str, message: str) -> None:
        self.diagnostics.append(
            Diagnostic(code, message, ("structure",), location=self.scope.loc(site))
        )

    def emit(self, call: ast.Call, target: Symbol, operation: str) -> None:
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
            return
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
            return
        if len(self.nodes) >= self.limits.max_graph_nodes:
            raise LimitExceeded
        self.definitions[definition.id] = definition
        invocation: Invocation = "submitted"
        if operation == "direct":
            invocation = (
                "unknown"
                if isinstance(target.function, ast.AsyncFunctionDef)
                else "blocking"
            )
        if invocation == "unknown":
            self.diagnostics.append(
                Diagnostic(
                    "ASYNC_INVOCATION",
                    "Completion of an async call is not established.",
                    ("cardinality",),
                    location=self.scope.loc(call),
                )
            )
        expansion = (
            Expansion("map", None) if operation == "map" else Expansion("single", 1)
        )
        self.nodes.append(
            WorkflowNode(
                f"n{len(self.nodes) + 1}",
                definition.name,
                definition.id,
                definition.kind,
                invocation,
                "unknown" if self.reach_unknown else "unconditional",
                expansion,
                self.scope.loc(call),
            )
        )

    def call(self, call: ast.Call) -> Symbol:
        factory = self.scope.factory(call)
        expr = call.func
        op = "direct"
        if isinstance(expr, ast.Attribute) and expr.attr in ("submit", "map"):
            op = expr.attr
            expr = expr.value
        target = self.expression(expr) if factory is None else UNKNOWN
        if factory is not None and isinstance(call.func, ast.Call):
            for keyword in call.func.keywords:
                self.expression(keyword.value)
        for arg in call.args:
            self.expression(arg)
        for kw in call.keywords:
            self.expression(kw.value)
        if factory is not None:
            if factory == UNKNOWN:
                self.warn(
                    call, "UNRESOLVED_FACTORY", "Cannot determine wrapper identity."
                )
            return factory
        if any(kw.arg in ("wait_for", None) for kw in call.keywords):
            self.explicit_dependencies = True
        self.emit(call, target, op)
        return UNKNOWN

    def expression(self, expr: ast.expr) -> Symbol:
        if isinstance(expr, ast.Call):
            return self.call(expr)
        if isinstance(expr, ast.Attribute):
            self.expression(expr.value)
            return self.scope.resolve(expr)
        if isinstance(expr, (ast.Name, ast.Constant)):
            return self.scope.resolve(expr)
        if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
            for item in expr.elts:
                self.expression(item)
        elif isinstance(expr, ast.Dict):
            for key, value in zip(expr.keys, expr.values, strict=True):
                if key:
                    self.expression(key)
                self.expression(value)
        elif isinstance(expr, (ast.Await, ast.Starred)):
            self.expression(expr.value)
        elif isinstance(expr, (ast.BinOp, ast.UnaryOp, ast.Subscript, ast.Slice)):
            for child in ast.iter_child_nodes(expr):
                if isinstance(child, ast.expr):
                    self.expression(child)
        else:
            self.scope.invalidate(expr)
            self.warn(
                expr,
                "UNSUPPORTED_EXPRESSION",
                "Expression may hide calls or conditional evaluation.",
            )
        return UNKNOWN

    def statement(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.ImportFrom, ast.Import)):
            self.scope.bind_import(stmt)
        elif isinstance(stmt, ast.Expr):
            self.expression(stmt.value)
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            if stmt.value is None:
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
        elif not isinstance(stmt, ast.Pass):
            self.warn(
                stmt,
                "UNSUPPORTED_CONTROL_FLOW",
                "Statement outside straight-line analysis.",
            )
            self.scope.invalidate(stmt)
            self.reach_unknown = True

    def extract(self, fn: Function, name: str) -> ParseResult:
        for stmt in fn.body:
            if isinstance(stmt, ast.Return):
                if stmt.value:
                    self.expression(stmt.value)
                break
            if isinstance(stmt, ast.Raise):
                self.warn(
                    stmt, "UNSUPPORTED_CONTROL_FLOW", "Explicit raise ends analysis."
                )
                break
            self.statement(stmt)
        if len(self.nodes) > 1 or self.explicit_dependencies:
            self.diagnostics.append(
                Diagnostic(
                    "DEPENDENCIES_NOT_ANALYZED",
                    "Dependency extraction is deferred.",
                    ("dependencies",),
                )
            )
        graph = WorkflowGraph(name, tuple(self.definitions.values()), tuple(self.nodes))
        return ParseResult(graph, tuple(self.diagnostics), fn.name)


def local_bindings(source: str, fn: Function, scope: Scope) -> bool:
    table = symtable.symtable(source, "<source>", "exec")
    for child in table.get_children():
        if child.get_name() == fn.name and child.get_lineno() == fn.lineno:
            for symbol in child.get_symbols():
                if symbol.is_local():
                    scope.names[symbol.get_name()] = (
                        UNKNOWN if symbol.is_parameter() else UNBOUND
                    )
            return True
    return False


class PythonAdapter:
    def __init__(self, framework: str):
        self.framework = framework

    def parse(
        self, source: str, *, entrypoint: str | None, limits: AnalysisLimits
    ) -> ParseResult:
        module = {"prefect": "prefect", "ironflow": "prefect_compat"}.get(
            self.framework
        )
        if module is None:
            return error("UNSUPPORTED_FRAMEWORK", "Choose prefect or ironflow.")
        try:
            tree = bounded_tree(source, limits)
            scope = Scope(module, Coordinates(source))
            flows, guard = discover(tree, scope)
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
            if not local_bindings(source, fn, scope):
                return error("UNSUPPORTED_SCOPE", "Cannot resolve function scope.")
            return Body(scope, limits).extract(fn, selected.definition.name)
        except (LimitExceeded, RecursionError):
            return error(
                "ANALYSIS_LIMIT_EXCEEDED",
                "Source, syntax tree or graph exceeds analysis limits.",
            )
        except (SyntaxError, ValueError, OverflowError):
            return error("SYNTAX_ERROR", "Cannot parse Python source.")
