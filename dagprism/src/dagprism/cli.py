"""Command-line projection of the static analysis API."""

import argparse
import os
import stat
import sys
from pathlib import Path
from typing import Any

from .contracts.analysis import Source, dumps, to_report
from .contracts.views import VIEWS, project_report, validate_selector
from .core.analysis import analyze_graph
from .core.model import DIMENSIONS, AnalysisLimits, Diagnostic
from .source import analyze_flow_project, analyze_flow_source


def _arguments() -> tuple[argparse.Namespace, argparse.ArgumentParser]:
    parser = argparse.ArgumentParser(
        prog="dagprism", description="Inspect workflows without running them."
    )
    commands = parser.add_subparsers(required=True)
    analyze = commands.add_parser(
        "analyze", help="Analyze Python source.", allow_abbrev=False
    )
    analyze.add_argument("file", help="UTF-8 source file, or - for stdin.")
    analyze.add_argument(
        "--framework",
        choices=("prefect", "ironflow"),
        default="prefect",
        help="Source adapter (default: prefect).",
    )
    analyze.add_argument("--entrypoint", help="Flow function name.")
    analyze.add_argument(
        "--project-root",
        help="Follow local imports under this root. FILE must be relative to it.",
    )
    analyze.add_argument(
        "--format",
        choices=("text", "json"),
        help="Output format (default: text for full reports, JSON for views).",
    )
    analyze.add_argument(
        "--view", choices=VIEWS, help="Select a JSON view of the analysis."
    )
    analyze.add_argument(
        "--node", help="Site ID for direct incoming and outgoing dependencies."
    )
    analyze.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 for partial reports. Errors always exit 2.",
    )
    args = parser.parse_args()
    if args.project_root is not None and args.file == "-":
        analyze.error("--project-root requires a relative file, not stdin")
    for value in (args.file, args.entrypoint, args.project_root, args.node):
        if value is not None and (not value.strip() or not _valid_utf8(value)):
            analyze.error("expected nonblank UTF-8 arguments")
    if args.view and args.format == "text":
        analyze.error("--view requires JSON output. Omit --format text.")
    try:
        validate_selector(args.view, args.node)
    except ValueError as exc:
        analyze.error(str(exc))
    return args, analyze


def _valid_utf8(value: str) -> bool:
    try:
        value.encode()
        return True
    except UnicodeError:
        return False


def _read(path: str, limit: int) -> bytes:
    if path == "-":
        if sys.stdin is None or sys.stdin.closed:
            raise OSError
        return sys.stdin.buffer.read(limit + 1)
    # Avoid blocking on named pipes. Only stdin accepts streamed data.
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError
        return stream.read(limit + 1)


def _report(args: argparse.Namespace) -> dict[str, Any]:
    if args.project_root is not None:
        return analyze_flow_project(
            args.project_root,
            entry_file=args.file,
            entrypoint=args.entrypoint,
            framework=args.framework,
        )
    filename = None if args.file == "-" else Path(args.file).name
    if filename is not None and not filename.strip():
        filename = None
    limit = AnalysisLimits().max_source_bytes
    try:
        data = _read(args.file, limit)
        source = data.decode("utf-8") if len(data) <= limit else None
    except (OSError, UnicodeError):
        error = Diagnostic(
            "SOURCE_READ_ERROR",
            "Expected a readable UTF-8 source file or stdin.",
            DIMENSIONS,
            "error",
        )
    else:
        if source is not None:
            return analyze_flow_source(
                source,
                filename=filename,
                entrypoint=args.entrypoint,
                framework=args.framework,
            )
        error = Diagnostic(
            "ANALYSIS_LIMIT_EXCEEDED",
            "Source exceeds the byte limit.",
            DIMENSIONS,
            "error",
        )
    return to_report(
        analyze_graph(None, diagnostics=(error,)),
        Source(
            "python",
            args.framework,
            filename,
            args.entrypoint,
        ),
    )


def _where(item: dict[str, Any], fallback: str) -> str:
    loc = item["location"]
    if not loc:
        return ""
    return f"  {loc.get('file', fallback)}:{loc['line']}:{loc['column']}"


def _text(report: dict[str, Any]) -> str:
    source = report["source"]
    name = source["entrypoint"] or source["filename"] or "source"
    lines = [f"{name}  [{source['framework']}]  {report['status']}"]
    filename = source["filename"] or "<stdin>"
    if graph := report["graph"]:
        summary = report["summary"]
        total = summary["planned_task_invocations"]
        lines.append(
            f"Task definitions: {summary['resolved_task_definitions']} | "
            f"nodes: {summary['logical_nodes']} | edges: {summary['edge_count']} | "
            f"planned task invocations: {total if total is not None else 'unknown'}"
        )
        for node in graph["nodes"]:
            exp = node["expansion"]
            count = exp["cardinality"]
            visits = node.get("repetitions", 1)
            details = [node["invocation"]]
            if exp["strategy"] != "single":
                details.append(
                    f"{exp['strategy']}[{count if count is not None else '?'}]"
                )
            if visits != 1:
                details.append(f"visits={visits if visits is not None else '?'}")
            if node["reachability"] != "unconditional":
                details.append(node["reachability"])
            lines.append(
                f"  {node['id']} {node['name']}  {' '.join(details)}"
                + _where(node, filename)
            )
        for edge in graph["edges"]:
            lines.append(
                f"  {edge['from']} -> {edge['to']}  {edge['kind']} ({edge['binding']})"
            )
    for diag in report["diagnostics"]:
        lines.append(
            f"{diag['severity']} {diag['code']}{_where(diag, filename)}  {diag['message']}"
        )
        if diag["code"] == "AMBIGUOUS_ENTRYPOINT":
            lines.append("  Select a flow with --entrypoint NAME.")
    # Names and paths originate in untrusted input. Keep terminal controls inert.
    return "\n".join(
        "".join(c if c.isprintable() else ascii(c)[1:-1] for c in line)
        for line in lines
    )


def main() -> int:
    args, parser = _arguments()
    report = _report(args)
    if args.view:
        try:
            projection = project_report(report, args.view, node=args.node)
        except ValueError as exc:
            parser.error(str(exc))
        output = dumps(projection)
    else:
        output = dumps(report) if args.format == "json" else _text(report)
    sys.stdout.buffer.write((output + "\n").encode(errors="backslashreplace"))
    if report["status"] == "error":
        return 2
    return int(args.strict and report["status"] == "partial")
