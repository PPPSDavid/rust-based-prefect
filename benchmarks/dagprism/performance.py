"""Reproducible DagPrism SDK, CLI, quality and optional token measurements."""

import argparse
import json
import platform
import subprocess
import tracemalloc
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from dagprism.contracts.analysis import dumps

from dagprism import analyze_flow_source, analyze_flow_sources

from . import context
from .cases import PREFECT_VERSION
from .validation import BASELINE, HERE, Record, replay, upstream

PREFIX = """from prefect import flow, task
@task
def step(x): return x
@flow
def run():
"""


@dataclass(frozen=True)
class Workload:
    name: str
    sources: dict[str, str]
    nodes: int
    edges: int
    total: int

    def analyze(self) -> Record:
        if self.name.startswith("modules-"):
            return analyze_flow_sources(self.sources, entry_file="main.py")
        return analyze_flow_source(self.sources["main.py"], filename="main.py")


def workloads() -> Iterator[Workload]:
    for n in (10, 100, 1000):
        chain = PREFIX + "    x = 0\n" + "    x = step.submit(x)\n" * n
        yield Workload(f"linear-{n}", {"main.py": chain}, n, n - 1, n)
        wide = PREFIX + "    step.submit(0)\n" * n
        yield Workload(f"wide-{n}", {"main.py": wide}, n, 0, n)
    for n in (1_000, 100_000, 1_000_000):
        source = PREFIX + f"    step.map(range({n}))\n"
        yield Workload(f"map-{n}", {"main.py": source}, 1, 0, n)
    for n in (1, 10, 100):
        modules = {
            f"task{i}.py": f"from prefect import task\n@task\ndef t{i}(): pass\n"
            for i in range(1, n)
        }
        imports = "".join(f"from task{i} import t{i}\n" for i in range(1, n))
        calls = "".join(f"    t{i}.submit()\n" for i in range(1, n))
        modules["main.py"] = imports + PREFIX + "    step.submit(0)\n" + calls
        yield Workload(f"modules-{n}", modules, n, 0, n)


def check(case: Workload, report: Record) -> bool:
    summary = report["summary"]
    return (
        report["status"] == "complete"
        and summary["logical_nodes"] == case.nodes
        and summary["edge_count"] == case.edges
        and summary["planned_task_invocations"] == case.total
    )


def statistics(a: list[float], b: list[float]) -> Record:
    first, repeat = median(a), median(b)
    return {
        "samples_ms": [a, b],
        "median_ms": first,
        "p95_ms": quantiles(a, n=100, method="inclusive")[94] if len(a) > 1 else None,
        "repeat_median_ms": repeat,
        "change_pct": 100 * (repeat - first) / first if first else None,
    }


def timing(call: Callable[[], str], expected: str, repetitions: int) -> Record:
    def samples() -> list[float]:
        times = []
        for _ in range(repetitions):
            start = perf_counter_ns()
            output = call()
            times.append((perf_counter_ns() - start) / 1e6)
            if output != expected:
                raise ValueError("Non-deterministic SDK or CLI output mismatch")
        return times

    return statistics(samples(), samples())


def benchmark(case: Workload, repetitions: int) -> Record:
    report = case.analyze()
    if not check(case, report):
        raise ValueError(f"{case.name}: unexpected scale or status {report['summary']}")
    expected = dumps(report) + "\n"

    def sdk() -> str:
        return dumps(case.analyze()) + "\n"

    sdk_time = timing(sdk, expected, repetitions)
    tracemalloc.start()
    try:
        sdk()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    with TemporaryDirectory() as root:
        for path, source in case.sources.items():
            (Path(root) / path).write_bytes(source.encode())
        args = [str(Path(root) / "main.py")]
        if case.name.startswith("modules-"):
            args = ["main.py", "--project-root", root]
        cli_time = timing(
            lambda: context.cli(*args, "--format", "json"), expected, repetitions
        )
    return {
        "name": case.name,
        "files": len(case.sources),
        "summary": report["summary"],
        "report_bytes": len(expected.encode()),
        "sdk_peak_bytes": peak,
        "sdk": sdk_time,
        "cli": cli_time,
    }


def markdown(data: Record) -> str:
    probes = data["quality"]["probes"]
    examples = data["quality"]["upstream"]
    lines = [
        "# DagPrism baseline",
        "",
        f"Revision {data['revision']}, Python {data['python']}, {data['platform']}. "
        f"Two batches of {data['repetitions']} samples per mode.",
        "",
        f"Prefect {PREFECT_VERSION} replay, {probes['complete']} complete, "
        f"{probes['partial']} partial, {probes['false_complete']} false complete. "
        f"Upstream coverage {sum(r['status'] == 'complete' for r in examples)}/{len(examples)} complete.",
        "",
        "| Case | SDK median ms | SDK A/A Δ % | CLI median ms | CLI A/A Δ % | SDK peak bytes | JSON bytes |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in data["scales"]:
        cells = [row["name"]]
        for mode in ("sdk", "cli"):
            delta = row[mode]["change_pct"]
            cells.extend(
                [
                    f"{row[mode]['median_ms']:.3f}",
                    f"{delta:+.1f}" if delta is not None else "n/a",
                ]
            )
        cells.extend([str(row["sdk_peak_bytes"]), str(row["report_bytes"])])
        lines.append("| " + " | ".join(cells) + " |")
    if tokens := data["token_context"]:
        lines.extend(
            [
                "",
                f"Payload tokens using {tokens['encoding']} ({tokens['tokenizer']}). No LLM calls.",
                "",
            ]
        )
        for group, totals in tokens["groups"].items():
            sizes = ", ".join(f"{k} {v}" for k, v in totals["tokens"].items())
            lines.append(
                f"- {group} — {sizes}. Focused rereads for unknown totals add {totals['unknown_focused_tokens']}."
            )
    else:
        lines.extend(["", "Token measurement disabled."])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, required=True, help="Report basename for .json and .md"
    )
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument(
        "--tokens", action="store_true", help="Requires Node and js-tiktoken@1.0.21"
    )
    args = parser.parse_args(argv)
    if args.repetitions < 1:
        parser.error("--repetitions must be positive")
    probes = replay(json.loads(BASELINE.read_text()))
    examples = upstream()
    if not probes["passed"] or not all(row["match"] for row in examples):
        parser.error(
            "Quality checks failed. Run python -m benchmarks.dagprism for details."
        )
    data = {
        "revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=HERE, text=True
        ).strip(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "repetitions": args.repetitions,
        "quality": {"prefect": PREFECT_VERSION, "probes": probes, "upstream": examples},
        "token_context": context.measure(examples) if args.tokens else None,
        "scales": [benchmark(case, args.repetitions) for case in workloads()],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.with_suffix(".json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8"
    )
    args.out.with_suffix(".md").write_text(markdown(data), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
