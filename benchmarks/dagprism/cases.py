"""Closed set of reviewed runtime probes, independent of analyzer predictions."""

from typing import NamedTuple


class Case(NamedTuple):
    flow: str
    runs: int
    args: tuple = ()
    diagnostic: str | None = None


CASES = {
    "unconsumed": Case("unconsumed", 0, (), "GENERATOR_INVOCATION"),
    "same_definition": Case("same_definition", 6),
    "accumulation": Case("accumulation", 4),
    "chain": Case("chain", 2),
    "diamond": Case("diamond", 4),
    "barrier": Case("barrier", 2),
    "empty": Case("empty", 1),
    "mapped": Case("mapped", 7),
    "zipped": Case("zipped", 2),
    "shared": Case("shared", 2),
    "repeated": Case("repeated", 6),
    "helper": Case("helper", 2),
    "true_arm": Case("conditional", 3, (True,), "DYNAMIC_CONTROL_FLOW"),
    "false_arm": Case("conditional", 1, (False,), "DYNAMIC_CONTROL_FLOW"),
    "runtime_input": Case("parameterized", 4, ([1, 2, 3, 4],), "UNKNOWN_CARDINALITY"),
    "carried": Case("carried", 4, (), "LOOP_CARRIED_DEPENDENCY"),
}
PREFECT_VERSION = "3.9.9"
