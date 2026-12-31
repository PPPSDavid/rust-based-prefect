"""Lexical binding rules for the supported Python subset."""

import ast
from collections.abc import MutableMapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .project import Project

from ..core.model import DefinitionKind, Location, WorkflowDefinition

Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Symbol:
    role: str
    definition: WorkflowDefinition | None = None
    function: Function | None = None


@dataclass(frozen=True)
class Scalar(Symbol):
    integer: int | None = None
    boolean: bool | None = None


def scalar(expr: ast.expr) -> Scalar | None:
    if isinstance(expr, ast.Constant):
        return Scalar(
            "scalar",
            integer=expr.value if type(expr.value) is int else None,
            boolean=expr.value if type(expr.value) is bool else None,
        )
    if (
        isinstance(expr, ast.UnaryOp)
        and isinstance(expr.op, (ast.USub, ast.UAdd))
        and isinstance(expr.operand, ast.Constant)
        and type(expr.operand.value) is int
    ):
        n = expr.operand.value
        return Scalar("scalar", integer=-n if isinstance(expr.op, ast.USub) else n)
    return None


@dataclass(frozen=True, kw_only=True)
class Reference(Symbol):
    path: str
    member: str | None
    depth: int
    site: Location
    dotted: tuple[str, ...] = ()
    allow_submodule: bool = True


@dataclass(frozen=True, kw_only=True)
class Problem(Symbol):
    code: str
    site: Location


UNKNOWN = Symbol("unknown")
IMPORTED = Symbol("imported")
UNBOUND = Symbol("unbound")
PARAMETER = Symbol("parameter")
PRINT = Symbol("print_builtin")


class Coordinates:
    """Translate AST byte offsets once per line, including non-ASCII prefixes."""

    def __init__(self, source: str, file: str | None = None):
        self.file = file
        self.lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self.columns: dict[int, dict[int, int]] = {}

    def __call__(self, node: ast.expr | ast.stmt | ast.alias) -> Location:
        line = self.lines[node.lineno - 1]
        if line.isascii():
            return Location(node.lineno, node.col_offset + 1, self.file)
        if node.lineno not in self.columns:
            offsets = {}
            pos = 0
            for column, char in enumerate(line, 1):
                offsets[pos] = column
                pos += len(char.encode())
            self.columns[node.lineno] = offsets
        return Location(
            node.lineno, self.columns[node.lineno][node.col_offset], self.file
        )


def literal(expr: ast.expr | None) -> str | None:
    if (
        isinstance(expr, ast.Constant)
        and isinstance(expr.value, str)
        and expr.value.strip()
    ):
        # Escaped lone surrogates cannot be emitted in a UTF-8 report.
        if expr.value.isascii() or all(
            not 0xD800 <= ord(c) <= 0xDFFF for c in expr.value
        ):
            return expr.value
    return None


def display(call: ast.Call, default: str) -> str | None:
    for kw in call.keywords:
        if kw.arg is None:
            return None
        if kw.arg == "name":
            return literal(kw.value)
    return default


class Scope:
    def __init__(
        self,
        module: str,
        loc: Coordinates,
        project: "Project | None" = None,
        depth: int = 0,
    ):
        self.project = project
        self.depth = depth
        self.module = module
        self.loc = loc
        self.names: MutableMapping[str, Symbol] = {
            "range": Symbol("range_builtin"),
            "print": PRINT,
        }
        self.context = ""
        self.modified: set[str] = set()
        self.exports = {"task", "flow"}
        if module == "prefect_compat":
            self.exports.update(("gate", "deployment_ref"))
        else:
            self.exports.add("unmapped")

    def exported(self, name: str) -> Symbol:
        return Symbol(name) if name in self.exports else IMPORTED

    def bind_import(self, stmt: ast.Import | ast.ImportFrom) -> None:
        for alias in stmt.names:
            if alias.name == "*":
                self.names.clear()
                if self.project:
                    self.project.wildcards.append(self.loc(stmt))
                continue
            symbol = IMPORTED
            if isinstance(stmt, ast.Import):
                name = alias.asname or alias.name.split(".")[0]
                if alias.name == self.module:
                    symbol = Symbol("module")
            else:
                name = alias.asname or alias.name
                if stmt.level == 0 and stmt.module == self.module:
                    symbol = self.exported(alias.name)
                elif (
                    self.module == "prefect"
                    and not stmt.level
                    and stmt.module == "prefect.assets"
                    and alias.name in {"materialize", "Asset"}
                ):
                    symbol = Symbol(alias.name)
            if self.project and symbol == IMPORTED:
                symbol = self.project.reference(self, stmt, alias)
                old = self.names.get(name)
                if (
                    isinstance(symbol, Reference)
                    and isinstance(old, Reference)
                    and old.path == symbol.path
                    and old.member is None
                    and symbol.member is None
                ):
                    symbol = replace(symbol, dotted=old.dotted + symbol.dotted)
            self.names[name] = symbol

    def resolve(self, expr: ast.expr) -> Symbol:
        if isinstance(expr, ast.Name):
            symbol = self.names.get(expr.id, UNKNOWN)
            if self.project and isinstance(symbol, Reference):
                if symbol.site.file == self.loc.file:
                    symbol = replace(symbol, depth=self.depth + 1)
                return self.project.resolve(symbol)
            return symbol
        if isinstance(expr, ast.Attribute):
            base = self.resolve(expr.value)
            if isinstance(base, Problem):
                return base
            if self.project and isinstance(base, Reference):
                return self.project.attribute(base, expr.attr)
            if base.role == "module" and expr.attr not in self.modified:
                return self.exported(expr.attr)
            if base in (IMPORTED, UNBOUND):
                return base
        return UNKNOWN

    def definition(
        self,
        site: ast.expr | ast.stmt,
        kind: DefinitionKind,
        name: str | None,
        fn: Function | None = None,
    ) -> Symbol:
        if not name:
            return UNKNOWN
        loc = self.loc(site)
        prefix = f"{loc.file}:" if loc.file else ""
        return Symbol(
            "definition",
            WorkflowDefinition(
                f"d{prefix}{loc.line}_{loc.column}{self.context}", name, kind, loc
            ),
            fn,
        )

    def bind_function(self, fn: Function) -> None:
        # Defaults and decorators can rebind previously discovered helpers.
        for expr in [*fn.decorator_list, *fn.args.defaults, *fn.args.kw_defaults]:
            if expr is not None:
                self.invalidate(expr)
        symbol = Symbol("function", function=fn) if not fn.decorator_list else UNKNOWN
        if len(fn.decorator_list) == 1:
            decorator = fn.decorator_list[0]
            name: str | None = fn.name
            if isinstance(decorator, ast.Call):
                name = display(decorator, fn.name) if not decorator.args else None
                decorator = decorator.func
            role = self.resolve(decorator).role
            if role == "materialize":
                name = self.materialization_name(fn, fn.decorator_list[0])
                role = "task"
            if role in ("flow", "task"):
                symbol = self.definition(
                    fn, "workflow" if role == "flow" else "task", name, fn
                )
                if role == "flow" and not name:
                    symbol = Symbol("dynamic_flow", function=fn)
        self.names[fn.name] = symbol

    def materialization_name(self, fn: Function, expr: ast.expr) -> str | None:
        # Prefect's materialize returns a MaterializingTask. The asset key
        # identifies data, while the decorated function identifies the task.
        if not isinstance(expr, ast.Call) or len(expr.args) != 1:
            return None
        if any(kw.arg != "name" for kw in expr.keywords):
            return None
        key = expr.args[0]
        if not literal(key) and self.resolve(key).role != "asset":
            return None
        return display(expr, fn.name)

    def factory(self, call: ast.Call) -> Symbol | None:
        role = self.resolve(call.func).role
        if (
            role == "Asset"
            and not call.args
            and len(call.keywords) == 1
            and call.keywords[0].arg == "key"
            and literal(call.keywords[0].value)
        ):
            return Symbol("asset")
        if role == "gate":
            return self.definition(call, "barrier", display(call, "gate"))
        if role == "deployment_ref":
            return self.definition(
                call, "workflow", literal(call.args[0]) if call.args else None
            )
        config = call.func
        if (
            isinstance(config, ast.Call)
            and self.resolve(config.func).role == "task"
            and not config.args
        ):
            if len(call.args) == 1 and not call.keywords:
                target = self.resolve(call.args[0])
                if target.role == "function" and target.function:
                    return self.definition(
                        call,
                        "task",
                        display(config, target.function.name),
                        target.function,
                    )
        return None

    def invalidate(self, stmt: ast.AST) -> None:
        """Forget possible writes in statements outside the linear subset."""
        for child in ast.walk(stmt):
            if isinstance(child, ast.Name) and isinstance(
                child.ctx, (ast.Store, ast.Del)
            ):
                self.names[child.id] = UNKNOWN
            elif isinstance(child, ast.Attribute) and isinstance(
                child.ctx, (ast.Store, ast.Del)
            ):
                base = self.resolve(child.value)
                if self.project and isinstance(base, Reference):
                    self.project.modified.add((base.path, child.attr))
                if base.role == "module":
                    self.modified.add(child.attr)
            elif isinstance(child, (Function, ast.ClassDef)):
                self.names[child.name] = UNKNOWN
            elif isinstance(child, ast.alias):
                if child.name == "*":
                    self.names.clear()
                    if self.project:
                        self.project.wildcards.append(self.loc(child))
                    continue
                self.names[child.asname or child.name.split(".")[0]] = UNKNOWN
            elif (
                isinstance(child, (ast.MatchAs, ast.MatchStar, ast.ExceptHandler))
                and child.name
            ):
                self.names[child.name] = UNKNOWN
            elif isinstance(child, ast.MatchMapping) and child.rest:
                self.names[child.rest] = UNKNOWN


def main_guard(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.If):
        return False
    test = stmt.test
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and literal(test.comparators[0]) == "__main__"
    )


def guard_target(guards: list[ast.If]) -> str | None:
    if len(guards) != 1 or len(guards[0].body) != 1 or guards[0].orelse:
        return None
    stmt = guards[0].body[0]
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        call = stmt.value
        if (
            isinstance(call.func, ast.Name)
            and sum(isinstance(c, ast.Call) for c in ast.walk(call)) == 1
        ):
            return call.func.id
    return None


def discover(tree: ast.Module, scope: Scope) -> tuple[dict[str, Symbol], str | None]:
    guards = []
    for stmt in tree.body:
        if isinstance(stmt, Function):
            scope.bind_function(stmt)
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            scope.bind_import(stmt)
        elif isinstance(stmt, ast.Assign) and all(
            isinstance(t, ast.Name) for t in stmt.targets
        ):
            value = stmt.value
            symbol = (
                scope.factory(value)
                if isinstance(value, ast.Call)
                else scope.names.get(value.id, UNKNOWN)
                if isinstance(value, ast.Name)
                else scalar(value) or scope.resolve(value)
            )
            scope.invalidate(value)
            for t in stmt.targets:
                if isinstance(t, ast.Name):
                    scope.names[t.id] = symbol or UNKNOWN
        else:
            if isinstance(stmt, ast.If) and main_guard(stmt):
                guards.append(stmt)
            scope.invalidate(stmt)
    local_functions = set(tree.body)
    flows = {
        name: s
        for name, s in scope.names.items()
        if s.function
        and s.function in local_functions
        and s.function.name == name
        and (
            s.role == "dynamic_flow"
            or (s.definition and s.definition.kind == "workflow")
        )
    }
    return flows, guard_target(guards) if guards and guards[-1] is tree.body[
        -1
    ] and "__name__" not in scope.names else None
