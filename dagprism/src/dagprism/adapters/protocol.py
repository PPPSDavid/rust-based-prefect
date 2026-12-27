"""Internal boundary for adapters. No discovery or runtime registration."""

from dataclasses import dataclass
from typing import Protocol

from ..core.model import AnalysisLimits, Diagnostic, Location, WorkflowGraph


@dataclass(frozen=True, slots=True)
class ParseResult:
    graph: WorkflowGraph | None
    diagnostics: tuple[Diagnostic, ...] = ()
    entrypoint: str | None = None
    call_paths: tuple[tuple[str, tuple[Location, ...]], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics))


class WorkflowAdapter(Protocol):
    def parse(
        self, source: str, *, entrypoint: str | None, limits: AnalysisLimits
    ) -> ParseResult: ...
