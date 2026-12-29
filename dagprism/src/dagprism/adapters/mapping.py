"""Static iterable sizes and compact invocation correspondence. No user evaluation."""

from dataclasses import dataclass

from ..core.model import MAX_INTEGER, Binding, Diagnostic, Expansion, Location, Strategy
from .python_symbols import Scalar, Symbol


@dataclass(frozen=True, eq=False)
class Value(Symbol):
    """A shared expression value. Only proven sequences carry a size."""

    producer: str | None = None
    items: tuple[Symbol, ...] = ()
    epoch: int = 0
    size: int | None = None
    mutable: bool = False
    serial: int = 0


def range_value(
    args: list[Symbol], location: Location, diagnostics: list[Diagnostic]
) -> Value:
    """Count a builtin range using integer arithmetic, even above sys.maxsize."""
    numbers = [
        arg.integer
        for arg in args
        if isinstance(arg, Scalar) and arg.integer is not None
    ]
    if any(isinstance(arg, Value) for arg in args):
        diagnostics.append(
            Diagnostic(
                "UNRESOLVED_INPUT",
                "Cannot trace dependencies through a computed range bound.",
                ("dependencies",),
                location=location,
            )
        )
    if not 1 <= len(args) <= 3 or (
        len(args) == 3 and isinstance(args[2], Scalar) and args[2].integer == 0
    ):
        diagnostics.append(
            Diagnostic(
                "INVALID_RANGE",
                "Expected one to three integer arguments and a nonzero step.",
                ("cardinality",),
                location=location,
            )
        )
        return Value("range")
    if len(numbers) != len(args):
        return Value("range")
    start, stop = (0, numbers[0]) if len(numbers) == 1 else numbers[:2]
    step = numbers[2] if len(numbers) == 3 else 1
    distance = stop - start if step > 0 else start - stop
    size = max(0, 1 + (distance - 1) // abs(step))
    return Value("range", size=size)


def expansion(
    inputs: list[Symbol],
    epoch: int,
    site: Location,
    diagnostics: list[Diagnostic],
    *,
    ironflow: bool,
) -> Expansion:
    sizes = []
    uncertain = False
    for value in inputs:
        if isinstance(value, Value) and value.role in (
            "container",
            "range",
            "map",
            "dict",
        ):
            current = value.role == "range" or value.epoch == epoch
            sizes.append(value.size if current else None)
        elif ironflow or value.role not in ("scalar", "unmapped"):
            uncertain = True
    strategy: Strategy = "zip" if len(sizes) > 1 else "map"
    known = {n for n in sizes if n is not None}
    if any(n > MAX_INTEGER for n in known):
        diagnostics.append(
            Diagnostic(
                "CARDINALITY_OUT_OF_RANGE",
                "Range size exceeds the JSON safe integer limit.",
                ("cardinality",),
                location=site,
            )
        )
        return Expansion(strategy, None)
    if len(known) > 1:
        diagnostics.append(
            Diagnostic(
                "MAP_LENGTH_MISMATCH",
                "Mapped inputs have different lengths.",
                ("cardinality", "instance_binding"),
                location=site,
            )
        )
        return Expansion(strategy, None)
    if uncertain:
        return Expansion("unknown" if sizes or len(inputs) > 1 else "map", None)
    if not sizes:
        diagnostics.append(
            Diagnostic(
                "MAP_MISSING_ITERABLE",
                "No iterable input for mapping.",
                ("cardinality",),
                location=site,
            )
        )
        return Expansion("unknown", None)
    return Expansion(strategy, None if None in sizes else sizes[0])


def binding(
    *, source_map: bool, target_map: bool, wait: bool, whole: bool, paired: bool
) -> Binding:
    if not target_map:
        return "collect" if source_map else "direct"
    if wait or whole:
        return "all_to_all" if source_map else "broadcast"
    if source_map and paired:
        return "pairwise"
    # A single future in one position of a mapped list only feeds that position.
    return "unknown"
