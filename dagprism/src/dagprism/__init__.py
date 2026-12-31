from .contracts.views import project_report
from .core.model import AnalysisLimits
from .source import analyze_flow_project, analyze_flow_source, analyze_flow_sources

__all__ = [
    "AnalysisLimits",
    "analyze_flow_source",
    "analyze_flow_sources",
    "analyze_flow_project",
    "compile_flow_source",
    "compile_and_forecast",
    "project_report",
]


def __getattr__(name: str):
    """Keep the legacy runtime compiler available on demand."""
    if name in {"compile_and_forecast", "compile_flow_source"}:
        from . import planner

        return getattr(planner, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
