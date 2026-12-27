"""Public source analysis, separate from the legacy runtime compiler."""

from typing import Any

from .adapters.python_source import PythonAdapter
from .contracts.analysis import Source, to_report
from .core.analysis import analyze_graph
from .core.model import AnalysisLimits


def analyze_flow_source(
    source: str,
    *,
    framework: str = "prefect",
    entrypoint: str | None = None,
    filename: str | None = None,
    limits: AnalysisLimits | None = None,
) -> dict[str, Any]:
    """Analyze a single Python module without loading it. Filename is metadata only."""
    limits = limits or AnalysisLimits()
    parsed = PythonAdapter(framework).parse(
        source, entrypoint=entrypoint, limits=limits
    )
    result = analyze_graph(parsed.graph, diagnostics=parsed.diagnostics, limits=limits)
    return to_report(
        result,
        Source("python", framework, filename, parsed.entrypoint or entrypoint),
        extensions={
            node_id: {
                "python": {
                    "call_path": [
                        {"line": loc.line, "column": loc.column} for loc in path
                    ]
                }
            }
            for node_id, path in parsed.call_paths
        },
    )
