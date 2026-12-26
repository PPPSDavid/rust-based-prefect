from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any

from .adapters.ironflow import IronFlowBindings
from .adapters.prefect import parse_statements
from .forecast import forecast_graph
from .ir import GraphIR


@dataclass
class CompileDiagnostics:
    warnings: list[str]
    fallback_required: bool


def _flow_statements(tree: ast.Module, flow_name: str) -> list[ast.stmt]:
    """Return statements to analyze: a single @flow body, a named function, or module-level code."""
    func_defs = [
        n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    if len(func_defs) == 1:
        return func_defs[0].body
    for func in func_defs:
        if func.name == flow_name:
            return func.body
    return list(tree.body)


def compile_flow_source(
    source: str,
    flow_name: str = "flow",
    task_names: dict[str, str] | None = None,
) -> tuple[GraphIR, CompileDiagnostics]:
    tree = ast.parse(source)
    extensions = IronFlowBindings()
    graph, warnings = parse_statements(
        _flow_statements(tree, flow_name),
        flow_name,
        task_names or {},
        bind=extensions.bind,
        resolve=extensions.resolve,
    )
    return graph, CompileDiagnostics(
        warnings=warnings, fallback_required=bool(warnings)
    )


def compile_and_forecast(
    source: str,
    flow_name: str = "flow",
    task_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    graph, diagnostics = compile_flow_source(source, flow_name, task_names=task_names)
    forecast = forecast_graph(graph)
    return {
        "manifest": graph.as_manifest(),
        "forecast": forecast,
        "diagnostics": {
            "warnings": diagnostics.warnings,
            "fallback_required": diagnostics.fallback_required,
        },
    }
