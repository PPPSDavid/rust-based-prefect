"""Bounded lexical call frames for ordinary, synchronous Python helpers."""

import ast
import symtable
from collections import ChainMap

from ..core.model import AnalysisLimits
from .dependencies import Argument, LimitExceeded
from .python_symbols import PARAMETER, UNBOUND, UNKNOWN, Function, Scope, Symbol, scalar


def bind(fn: Function, arguments: list[Argument]) -> dict[str, Symbol] | None:
    """Match supplied symbols to fixed parameters. Never evaluate defaults."""
    sig = fn.args
    positional = sig.posonlyargs + sig.args
    params = positional + sig.kwonlyargs
    keywords = {p.arg for p in sig.args + sig.kwonlyargs}
    values: dict[str, Symbol] = {}
    for i, arg in enumerate(arguments):
        if arg.unpacked:
            return None
        name = arg.name
        if name is None:
            if i >= len(positional):
                return None
            name = positional[i].arg
        elif name not in keywords:
            return None
        if name in values:
            return None
        values[name] = arg.value
    defaults = (
        [None] * (len(positional) - len(sig.defaults)) + sig.defaults + sig.kw_defaults
    )
    for param, default in zip(params, defaults, strict=True):
        if param.arg not in values:
            if default is None or (value := scalar(default)) is None:
                return None
            values[param.arg] = value
    return values


class Frames:
    """Module globals are shared. A caller's locals never leak into a callee."""

    def __init__(self, limits: AnalysisLimits):
        self.tables: dict[Function, tuple[Scope, symtable.SymbolTable]] = {}
        self.calls = 0
        self.remaining = limits.max_ast_nodes
        self.depth = limits.max_ast_depth

    def register(self, source: str, tree: ast.Module, module: Scope) -> None:
        table = symtable.symtable(source, "<source>", "exec")
        tables = {(t.get_name(), t.get_lineno()): t for t in table.get_children()}

        for stmt in tree.body:
            if isinstance(stmt, Function):
                child = tables.get((stmt.name, stmt.lineno))
                if child is not None:
                    self.tables[stmt] = (module, child)

    def scope(self, fn: Function) -> Scope | None:
        if fn not in self.tables:
            return None
        module, table = self.tables[fn]
        scope = Scope(module.module, module.loc, module.project, module.depth)
        scope.names = ChainMap({}, module.names)
        scope.modified = module.modified
        for symbol in table.get_symbols():
            if symbol.is_declared_global() and (
                symbol.is_assigned() or symbol.is_imported()
            ):
                module.names[symbol.get_name()] = UNKNOWN
            if symbol.is_local():
                scope.names[symbol.get_name()] = (
                    PARAMETER if symbol.is_parameter() else UNBOUND
                )
        return scope

    def supported(self, fn: Function, depth: int) -> bool:
        # Charge each expansion, including task-free fan-out and rejected bodies.
        if depth >= self.depth:
            raise LimitExceeded
        module, _ = self.tables[fn]
        self.calls += 1
        supported = isinstance(fn, ast.FunctionDef) and not (
            fn.args.vararg or fn.args.kwarg or getattr(fn, "type_params", ())
        )
        for node in ast.walk(fn):
            self.remaining -= 1
            if self.remaining < 0:
                raise LimitExceeded
            if isinstance(node, ast.Global):
                for name in node.names:
                    module.names[name] = UNKNOWN
            if node is fn:
                continue
            if isinstance(node, (ast.Yield, ast.YieldFrom, ast.Await)) or (
                isinstance(node, ast.stmt)
                and not isinstance(
                    node,
                    (
                        ast.If,
                        ast.For,
                        ast.Assign,
                        ast.AnnAssign,
                        ast.Import,
                        ast.ImportFrom,
                        ast.Expr,
                        ast.Pass,
                        ast.Return,
                    ),
                )
            ):
                supported = False
        return supported and all(
            scalar(d) is not None
            for d in [*fn.args.defaults, *fn.args.kw_defaults]
            if d is not None
        )
