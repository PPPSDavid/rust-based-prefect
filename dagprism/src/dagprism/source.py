"""Public source analysis, separate from the legacy runtime compiler."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .adapters.protocol import ParseResult
from .adapters.providers import (
    FilesystemSourceProvider,
    InMemorySourceProvider,
    SourceProvider,
)
from .adapters.python_source import PythonAdapter
from .contracts.analysis import Source, location_dict, to_report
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
    return _report(parsed, framework, filename, entrypoint, limits)


def analyze_flow_sources(
    sources: Mapping[str, str],
    *,
    entry_file: str,
    framework: str = "prefect",
    entrypoint: str | None = None,
    limits: AnalysisLimits | None = None,
) -> dict[str, Any]:
    """Analyze an explicit snapshot keyed by project-relative Python paths."""
    return _project(
        InMemorySourceProvider(sources),
        entry_file,
        framework,
        entrypoint,
        limits or AnalysisLimits(),
    )


def analyze_flow_project(
    project_root: str | Path,
    *,
    entry_file: str,
    framework: str = "prefect",
    entrypoint: str | None = None,
    limits: AnalysisLimits | None = None,
) -> dict[str, Any]:
    """Analyze a local Python project under one explicitly supplied import root."""
    return _project(
        FilesystemSourceProvider(project_root),
        entry_file,
        framework,
        entrypoint,
        limits or AnalysisLimits(),
    )


def _project(
    provider: SourceProvider,
    entry_file: str,
    framework: str,
    entrypoint: str | None,
    limits: AnalysisLimits,
) -> dict[str, Any]:
    parsed = PythonAdapter(framework).parse_project(
        provider, entry_file, entrypoint, limits
    )
    return _report(
        parsed, framework, entry_file if parsed.graph else None, entrypoint, limits
    )


def _report(
    parsed: ParseResult,
    framework: str,
    filename: str | None,
    entrypoint: str | None,
    limits: AnalysisLimits,
) -> dict[str, Any]:
    result = analyze_graph(parsed.graph, diagnostics=parsed.diagnostics, limits=limits)
    return to_report(
        result,
        Source("python", framework, filename, parsed.entrypoint or entrypoint),
        extensions={
            node_id: {"python": {"call_path": [location_dict(loc) for loc in path]}}
            for node_id, path in parsed.call_paths
        },
    )
