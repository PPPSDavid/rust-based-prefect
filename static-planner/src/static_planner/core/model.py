"""Value objects for an adapter's static plan, independent of any runtime."""

from dataclasses import dataclass
from typing import Literal, get_args

MAX_INTEGER = 2**53 - 1
Dimension = Literal[
    "structure", "identity", "dependencies", "instance_binding", "cardinality"
]
DIMENSIONS: tuple[Dimension, ...] = get_args(Dimension)
DefinitionKind = Literal["task", "workflow", "barrier"]
Strategy = Literal["single", "map", "zip", "cross_product", "unknown"]
Invocation = Literal["blocking", "submitted", "declarative", "unknown"]
Reachability = Literal["unconditional", "conditional", "unknown"]
Binding = Literal["direct", "pairwise", "broadcast", "collect", "all_to_all", "unknown"]
Relationship = Literal["data", "precedence"]


@dataclass(frozen=True, slots=True)
class AnalysisLimits:
    max_graph_nodes: int = 10_000
    max_graph_edges: int = 50_000
    max_source_bytes: int = 1_048_576
    max_ast_nodes: int = 100_000
    max_ast_depth: int = 100

    def __post_init__(self) -> None:
        for value in (
            self.max_graph_nodes,
            self.max_graph_edges,
            self.max_source_bytes,
            self.max_ast_nodes,
            self.max_ast_depth,
        ):
            if type(value) is not int or not 0 <= value <= MAX_INTEGER:
                raise ValueError("Expected a nonnegative safe integer limit")


@dataclass(frozen=True, slots=True, order=True)
class Location:
    """One-based Unicode code point coordinates."""

    line: int
    column: int


@dataclass(frozen=True, slots=True)
class WorkflowDefinition:
    id: str
    name: str
    kind: DefinitionKind
    location: Location | None = None


@dataclass(frozen=True, slots=True)
class Expansion:
    strategy: Strategy
    cardinality: int | None


@dataclass(frozen=True, slots=True)
class WorkflowNode:
    id: str
    name: str
    definition_id: str | None
    kind: DefinitionKind | Literal["unknown"]
    invocation: Invocation
    reachability: Reachability
    expansion: Expansion
    location: Location | None = None


@dataclass(frozen=True, slots=True)
class WorkflowEdge:
    source: str
    target: str
    kind: Relationship
    binding: Binding
    location: Location | None = None


@dataclass(frozen=True, slots=True)
class WorkflowGraph:
    name: str
    definitions: tuple[WorkflowDefinition, ...] = ()
    nodes: tuple[WorkflowNode, ...] = ()
    edges: tuple[WorkflowEdge, ...] = ()

    def __post_init__(self) -> None:
        # Snapshot adapter lists, including empty ones.
        object.__setattr__(self, "definitions", tuple(self.definitions))
        object.__setattr__(self, "nodes", tuple(self.nodes))
        object.__setattr__(self, "edges", tuple(self.edges))


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    message: str
    affects: tuple[Dimension, ...]
    severity: Literal["warning", "error"] = "warning"
    node_id: str | None = None
    location: Location | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "affects", tuple(self.affects))
