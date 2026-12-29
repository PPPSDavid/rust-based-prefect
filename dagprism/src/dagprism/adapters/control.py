"""Bounded traversal of Python branches and repeated call sites."""

import ast
from collections import ChainMap
from dataclasses import replace
from typing import TYPE_CHECKING

from ..core.model import MAX_INTEGER, Diagnostic
from .dependencies import LimitExceeded
from .mapping import Value
from .python_symbols import UNKNOWN, Scalar, Symbol

if TYPE_CHECKING:
    from .python_source import Body


CARRIED = Symbol("loop_carried")
MERGED = Symbol("merged")


def _writes(stmt: ast.For) -> set[str]:
    names = set()
    for node in ast.walk(stmt):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        if isinstance(node, ast.alias):
            names.add(node.asname or node.name.split(".")[0])
    return names


class Control:
    """Visit each arm once. Keep barriers and variables local to that arm."""

    def __init__(self, body: "Body"):
        self.body = body
        self.conditional = False
        self.repetitions: int | None = 1
        self.remaining = body.limits.max_ast_nodes + body.limits.max_graph_edges

    def charge(self, size: int) -> None:
        self.remaining -= size
        if self.remaining < 0:
            raise LimitExceeded

    def block(self, stmts: list[ast.stmt]) -> Symbol | None:
        b = self.body
        for index, stmt in enumerate(stmts):
            result = None
            if isinstance(stmt, ast.Return):
                return b.expression(stmt.value) if stmt.value else UNKNOWN
            if isinstance(stmt, ast.Raise):
                b.warn(
                    stmt, "UNSUPPORTED_CONTROL_FLOW", "Explicit raise ends analysis."
                )
                return UNKNOWN
            if isinstance(stmt, ast.If):
                result = self.branch(stmt)
            elif isinstance(stmt, ast.For):
                result = self.loop(stmt, stmts[index - 1] if index else None)
            else:
                b.statement(stmt)
            if result is not None:
                return result
        return None

    def branch(self, stmt: ast.If) -> Symbol | None:
        b = self.body
        test = stmt.test
        invert = False
        while isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            test = test.operand
            invert = not invert
        condition = b.expression(test)
        if isinstance(condition, Scalar) and condition.boolean is not None:
            return self.block(stmt.body if condition.boolean != invert else stmt.orelse)
        if isinstance(condition, Value):
            b.dependencies.partial(
                test,
                "UNRESOLVED_CONDITION",
                "Control dependencies are not represented by data edges.",
            )
        deps = b.dependencies
        names = b.scope.names
        before = deps.barriers
        escaped = deps.escaped
        self.charge(2 * (len(before) + len(escaped)))
        epoch = deps.epoch
        conditional, unknown = self.conditional, b.reach_unknown
        writes = set()
        exits = []
        terminated = []
        changes = []
        self.conditional = True
        for arm in (stmt.body, stmt.orelse):
            local: dict[str, Symbol] = {}
            b.scope.names = ChainMap(local, names)
            deps.barriers = before.copy()
            deps.escaped = escaped.copy()
            deps.epoch = epoch
            b.reach_unknown = unknown
            result = self.block(arm)
            terminated.append(result is not None)
            exits.append(result is not None or b.reach_unknown)
            writes.update(local)
            changes.append((deps.barriers, deps.escaped, deps.epoch))
        b.scope.names = names
        self.conditional = conditional
        b.reach_unknown = unknown or any(exits)
        for name in writes:
            names[name] = MERGED
        deps.barriers = before
        deps.escaped = escaped
        for barriers, mutated, end_epoch in changes:
            deps.escaped.update(mutated)
            deps.epoch = max(deps.epoch, end_epoch)
            if barriers != before:
                deps.partial(
                    stmt.test,
                    "CONDITIONAL_BARRIER",
                    "A branch-specific wait cannot order all later calls.",
                )
        if any(exits):
            b.warn(
                stmt,
                "UNSUPPORTED_CONTROL_FLOW",
                "A branch may exit before later calls.",
            )
        return UNKNOWN if all(terminated) else None

    def iterable(self, expr: ast.expr, value: Symbol) -> tuple[int | None, Symbol]:
        b = self.body
        deps = b.dependencies
        if isinstance(value, Value):
            if value.role == "range":
                return value.size, Scalar("scalar")
            if (
                value.role == "container"
                and value.epoch == deps.epoch
                and id(value) not in deps.escaped
            ):
                self.charge(len(value.items))
                if value.size == 1:
                    return 1, value.items[0]
                if all(isinstance(item, Scalar) for item in value.items):
                    return value.size, Scalar("scalar")
                if not any(isinstance(item, Value) for item in value.items):
                    return value.size, UNKNOWN
                deps.partial(
                    expr,
                    "UNRESOLVED_ITERATION",
                    "Cannot identify the producer for each element.",
                )
                return value.size, UNKNOWN
            deps.partial(
                expr,
                "UNRESOLVED_ITERATION",
                "Cannot trace iterable elements to individual producers.",
            )
            if value.role == "map" and value.epoch == deps.epoch:
                return value.size, UNKNOWN
        return None, UNKNOWN

    def accumulate(self, previous: ast.stmt | None, stmt: ast.For, count: int) -> bool:
        """Summarize a fresh list of submissions with one representative future."""
        b = self.body
        deps = b.dependencies
        if deps.ironflow or deps.loop is not None or self.repetitions != 1:
            return False
        match previous, stmt.target, stmt.body:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=ast.List(elts=[])),
                ast.Name(id=index),
                [
                    ast.Expr(
                        value=ast.Call(
                            func=method, args=[ast.Call() as call], keywords=[]
                        )
                    )
                ],
            ) if index != name:
                pass
            case _:
                return False
        match method, call.func:
            case (
                ast.Attribute(value=ast.Name(id=receiver), attr="append"),
                ast.Attribute(value=ast.Name() as task, attr="submit"),
            ) if receiver == name and task.id not in (index, name):
                pass
            case _:
                return False
        # Exclude aliases, reads of the growing list and argument side effects.
        args = [*call.args, *(kw.value for kw in call.keywords)]
        if any(
            not (
                isinstance(a, ast.Constant) or isinstance(a, ast.Name) and a.id == index
            )
            for a in args
        ):
            return False
        definition = b.scope.resolve(task).definition
        if not definition or definition.kind != "task":
            return False
        names = b.scope.names
        names[index] = Scalar("scalar")
        self.repetitions = count
        deps.loop = object()
        future = b.expression(call)
        deps.loop = None
        self.repetitions = 1
        names[index] = MERGED if count > 1 else Scalar("scalar")
        if isinstance(future, Value) and future.producer:
            deps.collected.add(future.producer)
            names[name] = replace(deps.container([future], mutable=True), size=count)
        else:
            names[name] = MERGED
        return True

    def loop(self, stmt: ast.For, previous: ast.stmt | None) -> Symbol | None:
        b = self.body
        if (
            not isinstance(stmt.target, ast.Name)
            or stmt.orelse
            or any(
                isinstance(n, (ast.Break, ast.Continue, ast.Return, ast.Raise))
                for n in ast.walk(stmt)
            )
        ):
            b.statement(stmt)
            return None
        value = b.expression(stmt.iter)
        count, item = self.iterable(stmt.iter, value)
        deps = b.dependencies
        if count == 0:
            return None
        if (
            count is not None
            and count <= MAX_INTEGER
            and value.role == "range"
            and isinstance(stmt.iter, ast.Call)
            and all(isinstance(arg, ast.Constant) for arg in stmt.iter.args)
            and self.accumulate(previous, stmt, count)
        ):
            return None
        names = b.scope.names
        start = len(b.nodes)
        epoch = deps.epoch
        if count == 1:
            names[stmt.target.id] = item
            result = self.block(stmt.body)
            if (
                isinstance(value, Value)
                and value.mutable
                and (id(value) in deps.escaped or epoch != deps.epoch)
            ):
                self.mutation(stmt, start)
            return result
        outer = self.repetitions
        self.repetitions = None if count is None or outer is None else outer * count
        if self.repetitions is not None and self.repetitions > MAX_INTEGER:
            b.diagnostics.append(
                Diagnostic(
                    "REPETITIONS_OUT_OF_RANGE",
                    "Loop visits exceed the JSON safe integer range.",
                    ("cardinality",),
                    location=b.scope.loc(stmt),
                )
            )
            self.repetitions = None
        # A read before the body's first write might refer to an earlier iteration.
        writes = _writes(stmt)
        for name in writes:
            names[name] = CARRIED
        names[stmt.target.id] = item
        barriers = deps.barriers
        self.charge(len(barriers))
        deps.barriers = barriers.copy()
        # Only containers existing before the loop can carry mutations
        # between visits. Newly constructed task arguments are fresh.
        cutoff = deps.containers
        previous_escape, deps.oldest_escape = deps.oldest_escape, None
        parent, deps.loop = deps.loop, object()
        self.block(stmt.body)
        deps.loop = parent
        if deps.barriers != barriers:
            deps.partial(
                stmt.iter,
                "LOOP_CARRIED_DEPENDENCY",
                "Ordering between iterations cannot be represented by a self-edge.",
            )
        if epoch != deps.epoch or (
            deps.oldest_escape is not None and deps.oldest_escape <= cutoff
        ):
            self.mutation(stmt, start)
        if previous_escape is not None:
            deps.oldest_escape = min(
                previous_escape, deps.oldest_escape or previous_escape
            )
        deps.barriers = barriers
        for name in writes:
            names[name] = MERGED
        self.repetitions = outer
        return None

    def mutation(self, stmt: ast.For, start: int) -> None:
        nodes = self.body.nodes
        self.charge(len(nodes) - start)
        for i in range(start, len(nodes)):
            nodes[i] = replace(nodes[i], repetitions=None)
        self.body.diagnostics.append(
            Diagnostic(
                "LOOP_MUTATION",
                "Mutation may change subsequent iterations.",
                ("cardinality", "dependencies"),
                location=self.body.scope.loc(stmt),
            )
        )
