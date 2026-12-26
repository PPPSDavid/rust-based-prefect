"""Translate the legacy Prefect-style submit/map subset to graph nodes."""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterator

from ..ir import GraphIR, TaskNode


def parse_statements(
    statements: list[ast.stmt],
    flow_name: str,
    name_lookup: dict[str, str],
    *,
    bind: Callable[[str, ast.expr], str | None] | None = None,
    resolve: Callable[[ast.expr, str | None, str], tuple[str, str] | None]
    | None = None,
) -> tuple[GraphIR, list[str]]:
    nodes: list[TaskNode] = []
    bound_nodes: dict[str, str] = {}
    warnings: list[str] = []
    counter = 0
    task_instance_counts: dict[str, int] = {}

    def _make_node(task_name: str, op_type: str, deps: list[str]) -> TaskNode:
        nonlocal counter
        counter += 1
        instance = task_instance_counts.get(task_name, 0)
        task_instance_counts[task_name] = instance + 1
        return TaskNode(
            node_id=f"n{counter}",
            task_name=task_name,
            op_type=op_type,
            deps=deps,
            label=f"{task_name}-{instance}",
        )

    def emit(call: ast.Call) -> str | None:
        nested_dep_ids: list[str] = []
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in {
            "submit",
            "map",
        }:
            return None
        for arg in _arguments(call):
            nested = _locate_task_call(arg)
            if nested is not None:
                nested_id = emit(nested)
                if nested_id is not None:
                    nested_dep_ids.append(nested_id)
        op = call.func.attr
        target = _submit_target_name(call.func.value)
        special = resolve(call.func.value, target, op) if resolve else None
        if special is not None:
            symbol, op = special
        else:
            symbol = name_lookup.get(target, target) if target else "unknown_task"
        deps = _dependencies(call, bound_nodes)
        node = _make_node(symbol, op, list(dict.fromkeys([*deps, *nested_dep_ids])))
        nodes.append(node)
        return node.node_id

    for stmt in _statements(statements, warnings):
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            name = stmt.targets[0].id
            call = _locate_task_call(stmt.value)
            node_id = (
                emit(call) if call else bound_nodes.get(_binding(stmt.value), None)
            )
            if bind:
                warning = bind(name, stmt.value)
                if warning:
                    warnings.append(warning)
            if node_id is not None:
                bound_nodes[name] = node_id
            else:
                bound_nodes.pop(name, None)
        elif isinstance(stmt, (ast.Expr, ast.Return)) and stmt.value is not None:
            call = _locate_task_call(stmt.value)
            if call is None and isinstance(stmt, ast.Return):
                call = _find_map_call(stmt.value)
            if call is not None:
                emit(call)

    if any(node.task_name == "unknown_task" for node in nodes):
        warnings.append("Unresolved task symbol; fallback required.")
    return GraphIR(flow_name=flow_name, nodes=nodes), warnings


def _submit_target_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id == "cast" and len(node.args) >= 2:
            inner = node.args[1]
            if isinstance(inner, ast.Name):
                return inner.id
    return None


def _arguments(call: ast.Call) -> Iterator[ast.expr]:
    yield from call.args
    for kw in call.keywords:
        if kw.arg == "wait_for" and isinstance(kw.value, (ast.List, ast.Tuple)):
            yield from kw.value.elts
        else:
            yield kw.value


def _binding(expr: ast.expr) -> str:
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr == "result"
    ):
        expr = expr.func.value
    return expr.id if isinstance(expr, ast.Name) else ""


def _dependencies(call: ast.Call, bound_nodes: dict[str, str]) -> list[str]:
    return [
        bound_nodes[name]
        for arg in _arguments(call)
        if (name := _binding(arg)) in bound_nodes
    ]


def _find_map_call(node: ast.AST) -> ast.Call | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr == "map":
            return node
    for child in ast.iter_child_nodes(node):
        found = _find_map_call(child)
        if found is not None:
            return found
    return None


def _locate_task_call(node: ast.AST) -> ast.Call | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr in {"submit", "map"}:
            return node
        if node.func.attr == "result":
            return _locate_task_call(node.func.value)
    return None


def _bounded_range(node: ast.AST) -> int | None:
    if not isinstance(node, ast.Call):
        return None
    if not isinstance(node.func, ast.Name) or node.func.id != "range":
        return None
    if (
        len(node.args) == 1
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, int)
    ):
        value = node.args[0].value
        return value if value >= 0 else None
    return None


def _statements(statements: list[ast.stmt], warnings: list[str]) -> Iterator[ast.stmt]:
    for stmt in statements:
        if isinstance(stmt, ast.For):
            unrolled = _bounded_range(stmt.iter)
            if unrolled is None:
                warnings.append("Non-bounded loop detected; fallback required.")
                continue
            for _ in range(unrolled):
                yield from _statements(stmt.body, warnings)
        elif isinstance(stmt, ast.If):
            warnings.append("Conditional detected; path-sensitive compile is limited.")
        else:
            yield stmt
