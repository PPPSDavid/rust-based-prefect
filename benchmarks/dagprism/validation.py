"""Replay pinned observations without importing Prefect or executing sample code."""

import ast
import hashlib
import json
from pathlib import Path
from typing import Any

from dagprism import analyze_flow_source

from .cases import CASES, PREFECT_VERSION

HERE = Path(__file__).resolve().parent
BASELINE = HERE / "prefect-runs.json"
SOURCE = HERE / "flows.py"
DIMENSIONS = ("definitions", "cardinality", "dependencies")
Record = dict[str, Any]


def digest() -> str:
    signature = SOURCE.read_bytes() + b"\0" + (HERE / "cases.py").read_bytes()
    return hashlib.sha256(signature).hexdigest()


def upstream() -> list[Record]:
    folder = HERE / "upstream"
    rows = []
    for item in json.loads((folder / "manifest.json").read_text(encoding="utf-8")):
        file = item["file"]
        if Path(file).name != file or not file.endswith(".py.txt"):
            raise ValueError("Expected a local text snapshot")
        content = (folder / file).read_bytes()
        if hashlib.sha256(content).hexdigest() != item["sha256"]:
            raise ValueError(f"Changed snapshot: {file}")
        r = analyze_flow_source(
            content.decode(),
            entrypoint=item["entrypoint"],
            filename=file.removesuffix(".txt"),
        )
        summary = r["summary"] or {}
        actual = {
            "status": r["status"],
            "definitions": summary.get("resolved_task_definitions"),
            "nodes": summary.get("logical_nodes"),
            "total": summary.get("planned_task_invocations"),
            "codes": sorted({d["code"] for d in r["diagnostics"]}),
            "edges": sorted(
                [e["from"], e["to"], e["kind"]]
                for e in (r["graph"] or {}).get("edges", [])
            ),
        }
        rows.append(
            {
                "file": file,
                "entrypoint": item["entrypoint"],
                "match": actual == item["expected"],
                **actual,
            }
        )
    return rows


def static_plan(flow: str) -> Record:
    source = SOURCE.read_text(encoding="utf-8")
    r = analyze_flow_source(source, entrypoint=flow, filename=SOURCE.name)
    graph = r["graph"]
    if not graph:
        raise ValueError(f"Failed to extract {flow}: {r['diagnostics']}")
    # Fixture labels are explicit constants. No inference from display names,
    # task order, dynamic keys, or runtime UUIDs shared between different runs.
    tree = ast.parse(source)
    definitions = {
        n.lineno: n.name for n in tree.body if isinstance(n, ast.FunctionDef)
    }
    functions = {
        d["id"]: definitions[d["location"]["line"]] for d in graph["definitions"]
    }
    labels = {
        (call.lineno, call.col_offset + 1): kw.value.value
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        for kw in call.keywords
        if kw.arg == "site"
        and isinstance(kw.value, ast.Constant)
        and isinstance(kw.value.value, str)
    }
    sites: dict[str, list[Any]] = {}
    ids = {}
    for n in graph["nodes"]:
        loc = n["location"]
        label = labels[loc["line"], loc["column"]]
        if label in sites:
            raise ValueError(f"Ambiguous probe label {label}")
        count = n["expansion"]["cardinality"]
        visits = n.get("repetitions", 1)
        sites[label] = [
            functions[n["definition_id"]],
            count * visits if count is not None and visits is not None else None,
        ]
        ids[n["id"]] = label
    relations = sorted(
        (ids[e["from"]], ids[e["to"]], e["kind"], e["binding"]) for e in graph["edges"]
    )
    coverage = []
    for upstream_site, downstream_site, _, binding in relations:
        left = sites[upstream_site][1]
        right = sites[downstream_site][1]
        if left is None or right is None or binding == "unknown":
            coverage.append(None)
            continue
        pairs = {
            "direct": 1,
            "pairwise": left,
            "collect": left,
            "broadcast": right,
            "all_to_all": left * right,
        }[binding]
        coverage.append([left, right, pairs])
    return {
        "sites": sites,
        "total": r["summary"]["planned_task_invocations"],
        "status": r["status"],
        "codes": sorted({d["code"] for d in r["diagnostics"]}),
        "edges": [[a, b, kind] for a, b, kind, _ in relations],
        "coverage": coverage,
    }


def compare(plan: Record, observed: Record) -> list[str]:
    """Compare full plans only. A zero-width map has no runtime identity."""
    actual = observed["sites"]
    planned = {k: v for k, v in plan["sites"].items() if v[1] != 0}
    failures = []
    if {k: v[0] for k, v in planned.items()} != {k: v[0] for k, v in actual.items()}:
        failures.append("definitions")
    if {k: v[1] for k, v in planned.items()} != {
        k: v[1] for k, v in actual.items()
    } or plan["total"] != sum(v[1] for v in actual.values()):
        failures.append("cardinality")
    if plan["edges"] != observed["edges"] or plan["coverage"] != observed["coverage"]:
        failures.append("dependencies")
    return failures


def replay(snapshot: Record) -> Record:
    if snapshot["version"] != PREFECT_VERSION or snapshot["source_sha256"] != digest():
        raise ValueError("Stale Prefect version or fixture digest")
    if snapshot["cases"].keys() != CASES.keys():
        raise ValueError("Expected exactly the reviewed probes")
    rows = []
    checked = dict.fromkeys(DIMENSIONS, 0)
    matched = checked.copy()
    for label, case in CASES.items():
        plan = static_plan(case.flow)
        runs = snapshot["cases"][label]
        actual = sum(v[1] for v in runs["sites"].values())
        complete = plan["status"] == "complete"
        expected = (
            complete
            if not case.diagnostic
            else (plan["status"] == "partial" and case.diagnostic in plan["codes"])
        )
        failures = compare(plan, runs) if complete else None
        if failures is not None:
            for key in checked:
                checked[key] += 1
                matched[key] += int(key not in failures)
        valid_total = plan["total"] is None or plan["total"] == actual
        rows.append(
            {
                "case": label,
                "status": plan["status"],
                "codes": plan["codes"],
                "planned": plan["total"],
                "observed": actual,
                "mismatches": failures,
                "passed": expected
                and not failures
                and actual == case.runs
                and valid_total,
            }
        )
    complete_count = checked["definitions"]
    return {
        "rows": rows,
        "checked": checked,
        "matched": matched,
        "complete": complete_count,
        "partial": len(rows) - complete_count,
        "false_complete": sum(bool(row["mismatches"]) for row in rows),
        "passed": all(row["passed"] for row in rows),
    }
