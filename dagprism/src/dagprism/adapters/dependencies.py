"""Bounded provenance of Python values within a single straight-line flow."""

import ast
from dataclasses import dataclass, replace
from typing import Literal

from ..core.model import (
    AnalysisLimits,
    Binding,
    Diagnostic,
    Expansion,
    Location,
    Relationship,
    WorkflowEdge,
    WorkflowNode,
)
from .mapping import Value, binding, expansion
from .python_symbols import UNKNOWN, Coordinates, Symbol


class LimitExceeded(Exception):
    pass


@dataclass(frozen=True)
class Argument:
    site: ast.expr
    value: Symbol
    name: str | None = None
    unpacked: bool = False


Usage = Literal["data", "wait", "skip", "unsupported", "state"]


def prefect_usage(arg: Argument, index: int, op: str) -> Usage:
    if arg.name == "return_state":
        return (
            "skip"
            if isinstance(arg.site, ast.Constant) and arg.site.value is False
            else "state"
        )
    if arg.name == "deferred" and op == "map":
        return "unsupported"
    return "wait" if arg.name == "wait_for" else "data"


def ironflow_usage(arg: Argument, index: int, op: str) -> Usage:
    if op == "direct":
        return "data"
    if arg.name == "wait_for":
        return "wait"
    if op == "map":
        if arg.name == "values" or (arg.name is None and index == 0):
            return "data"
        return "wait" if arg.name is None and index == 1 else "unsupported"
    if arg.name == "detach":
        return "skip" if isinstance(arg.site, ast.Constant) else "unsupported"
    return "data"


def valid_ironflow_map(arguments: list[Argument]) -> bool:
    """Bind map(values, wait_for=None) only when positions are unambiguous."""
    parameters = ("values", "wait_for")
    bound: set[str] = set()
    for index, arg in enumerate(arguments):
        if arg.unpacked or (arg.name is None and index >= len(parameters)):
            return False
        name = arg.name or parameters[index]
        if name not in parameters or name in bound:
            return False
        bound.add(name)
    return "values" in bound


def ironflow_resolves(value: Value, depth: int, *, wait: bool, mapping: bool) -> bool:
    # _resolve handles one future at a time. map and wait_for iterate one level.
    if value.role == "result":
        return not wait
    if wait or mapping:
        return (depth == 0 and value.role == "map") or (
            depth == 1 and value.role == "future"
        )
    return depth == 0 and value.role == "future"


class Dependencies:
    def __init__(
        self,
        module: str,
        loc: Coordinates,
        limits: AnalysisLimits,
        diagnostics: list[Diagnostic],
    ):
        self.ironflow = module == "prefect_compat"
        self.usage = ironflow_usage if self.ironflow else prefect_usage
        self.loc = loc
        self.limits = limits
        self.diagnostics = diagnostics
        self.edges: list[WorkflowEdge] = []
        self.bindings: dict[tuple[str, str, Relationship], Binding] = {}
        self.unpaired: set[str] = set()
        self.invalid_maps: set[str] = set()
        # A submit never consumes the ordering guarantee of a prior wait.
        self.barriers: dict[str, Location] = {}
        self.collected: set[str] = set()
        self.mapped: set[str] = set()
        self.loop: object | None = None
        self.contexts: dict[str, object | None] = {}
        # Keep references alive so identity keys cannot be reused during this parse.
        self.escaped: dict[int, tuple[Value, str]] = {}
        self.epoch = 0
        self.visits = 0
        self.containers = 0
        self.oldest_escape: int | None = None

    def invalidate(self) -> None:
        # An unsupported write can also change an aliased container.
        self.epoch += 1

    def partial(self, site: ast.expr, code: str, message: str) -> None:
        self.diagnostics.append(
            Diagnostic(code, message, ("dependencies",), location=self.loc(site))
        )

    def container(
        self,
        items: list[Symbol],
        *,
        dictionary: bool = False,
        sized: bool = False,
        mutable: bool = False,
    ) -> Value:
        self.containers += 1
        return Value(
            "dict" if dictionary else "container",
            items=tuple(items),
            epoch=self.epoch,
            size=len(items) if sized else None,
            mutable=mutable or dictionary,
            serial=self.containers,
        )

    def result(self, call: ast.Call, value: Value) -> Symbol:
        assert value.producer is not None
        if call.args or call.keywords:
            self.partial(
                call,
                "UNSUPPORTED_RESULT",
                "Only a no-argument future.result() establishes a wait.",
            )
            return UNKNOWN
        self.barriers.setdefault(value.producer, self.loc(call))
        return Value("result", producer=value.producer)

    def map_expansion(
        self, arguments: list[Argument], site: Location, node_id: str
    ) -> Expansion:
        if (self.ironflow and not valid_ironflow_map(arguments)) or any(
            a.unpacked for a in arguments
        ):
            self.unpaired.add(node_id)
            return Expansion("unknown", None)
        inputs = [
            UNKNOWN if id(a.value) in self.escaped else a.value
            for i, a in enumerate(arguments)
            if self.usage(a, i, "map") == "data"
        ]
        before = len(self.diagnostics)
        result = expansion(
            inputs, self.epoch, site, self.diagnostics, ironflow=self.ironflow
        )
        if any(
            d.code in ("MAP_LENGTH_MISMATCH", "MAP_MISSING_ITERABLE")
            for d in self.diagnostics[before:]
        ):
            self.invalid_maps.add(node_id)
        if len(self.diagnostics) > before or result.strategy == "unknown":
            self.unpaired.add(node_id)
        return result

    def edge(
        self,
        source: str,
        target: str,
        kind: Relationship,
        location: Location,
        *,
        whole: bool = False,
        paired: bool = False,
    ) -> None:
        if len(self.edges) >= self.limits.max_graph_edges:
            raise LimitExceeded
        relation = binding(
            source_map=source in self.mapped,
            target_map=target in self.mapped,
            wait=kind == "precedence",
            whole=whole,
            paired=paired
            and target not in self.unpaired
            and source not in self.invalid_maps,
        )
        if self.contexts[source] is not self.contexts[target]:
            # A single producer is shared across visits. Pairwise within one
            # map does not prove a global pairing across repeated maps.
            if (
                source in self.collected
                and self.contexts[target] is None
                and target not in self.mapped
            ):
                relation = "collect"
            elif self.contexts[source] is not None:
                relation = "unknown"
            elif relation == "direct":
                relation = "broadcast"
            elif relation in ("pairwise", "collect"):
                relation = "unknown"
        key = (source, target, kind)
        if self.bindings.setdefault(key, relation) != relation:
            # One logical relation cannot encode both pairwise and shared consumption.
            self.bindings[key] = "unknown"
        self.edges.append(WorkflowEdge(source, target, kind, relation, location))

    def resolved_edges(self) -> tuple[WorkflowEdge, ...]:
        return tuple(
            replace(e, binding=self.bindings[e.source, e.target, e.kind])
            for e in self.edges
        )

    def connect(
        self, node: WorkflowNode, arg: Argument, *, wait: bool, mapping: bool
    ) -> None:
        """Walk aliases iteratively. A shared subtree can be referenced exponentially often."""
        if arg.unpacked:
            self.partial(
                arg.site, "UNRESOLVED_ARGUMENTS", "Cannot resolve argument unpacking."
            )
            return
        shared = (
            mapping
            and not wait
            and isinstance(arg.value, Value)
            and arg.value.role == "unmapped"
        )
        root = (
            arg.value.items[0] if isinstance(arg.value, Value) and shared else arg.value
        )
        stack = [(root, 0)]
        seen: set[tuple[int, int]] = set()
        location = self.loc(arg.site)
        while stack:
            value, depth = stack.pop()
            self.visits += 1
            if self.visits > self.limits.max_ast_nodes + self.limits.max_graph_edges:
                raise LimitExceeded
            escape = self.escaped.get(id(value))
            if (
                isinstance(value, Value)
                and (value.epoch != self.epoch or (escape and escape[1] != node.id))
                and value.role in ("container", "dict", "map")
            ):
                self.partial(
                    arg.site,
                    "MUTATED_INPUT",
                    "This collection may have changed after a write or call.",
                )
                continue
            if isinstance(value, Value) and value.role == "unmapped":
                self.partial(
                    arg.site,
                    "UNRESOLVED_INPUT",
                    "Only top-level unmapped inputs are supported.",
                )
                continue
            if isinstance(value, Value) and value.role in ("container", "dict"):
                if (
                    value.role == "dict"
                    and depth == 0
                    and (mapping or wait)
                    and not shared
                ):
                    self.partial(
                        arg.site,
                        "UNRESOLVED_INPUT",
                        "Iterating a dictionary cannot establish dependencies on its values.",
                    )
                    continue
                if value.mutable and not wait and (not mapping or shared or depth > 0):
                    self.escaped[id(value)] = (value, node.id)
                    self.oldest_escape = min(
                        self.oldest_escape or value.serial, value.serial
                    )
                key = (id(value), min(depth, 2))
                if key not in seen:
                    seen.add(key)
                    stack.extend((item, depth + 1) for item in value.items)
                continue
            if wait and (
                value.role not in ("future", "map") or (self.ironflow and depth > 1)
            ):
                self.partial(
                    arg.site, "UNRESOLVED_WAIT_FOR", "Cannot prove a wait target."
                )
                continue
            if not isinstance(value, Value) or value.producer is None:
                continue
            if self.ironflow and not ironflow_resolves(
                value, depth, wait=wait, mapping=mapping
            ):
                self.partial(
                    arg.site,
                    "UNRESOLVED_INPUT",
                    "IronFlow cannot guarantee resolution of this future argument.",
                )
                continue
            self.edge(
                value.producer,
                node.id,
                "precedence" if wait else "data",
                location,
                whole=shared,
                paired=depth == 0 and value.role == "map",
            )
            if self.ironflow and wait:
                # IronFlow waits on the coordinator before returning from submit.
                self.barriers.setdefault(value.producer, location)

    def invocation(
        self, node: WorkflowNode, arguments: list[Argument], op: str
    ) -> Symbol:
        self.contexts[node.id] = self.loop
        mapping = op == "map"
        if mapping:
            self.mapped.add(node.id)
            if self.ironflow and not valid_ironflow_map(arguments):
                self.diagnostics.append(
                    Diagnostic(
                        "UNRESOLVED_MAP_ARGUMENTS",
                        "Cannot bind IronFlow map(values, wait_for=None).",
                        ("dependencies",),
                        node_id=node.id,
                        location=node.location,
                    )
                )
                return UNKNOWN
        state_return = False
        for source, location in self.barriers.items():
            self.edge(source, node.id, "precedence", location)
        for index, arg in enumerate(arguments):
            usage = self.usage(arg, index, op)
            if usage == "skip":
                continue
            if usage in ("unsupported", "state"):
                self.partial(
                    arg.site,
                    "UNSUPPORTED_CALL_OPTION",
                    "Cannot infer dependencies for this call option.",
                )
                state_return |= usage == "state"
                continue
            if (
                usage == "wait"
                and isinstance(arg.site, ast.Constant)
                and arg.site.value is None
            ):
                continue
            self.connect(node, arg, wait=usage == "wait", mapping=mapping)
        if node.invocation == "blocking":
            assert node.location is not None
            self.barriers = {node.id: node.location}
        if state_return or node.invocation == "unknown":
            return UNKNOWN
        role = "map" if mapping else "future" if op == "submit" else "result"
        return Value(
            role,
            producer=node.id,
            epoch=self.epoch,
            size=node.expansion.cardinality if mapping else None,
        )
