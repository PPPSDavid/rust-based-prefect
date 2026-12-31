"""Optional payload accounting. Never import or execute corpus source."""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

from dagprism.contracts.analysis import dumps

import dagprism

from .cases import CASES
from .validation import HERE, SOURCE, Record

SRC = HERE.parents[1] / "dagprism" / "src"
ENCODING = "o200k_base"
TOKENIZER = "1.0.21"


def cli(*args: str) -> str:
    data = subprocess.check_output(
        [sys.executable, "-P", "-m", "dagprism", "analyze", *args],
        env={**os.environ, "PYTHONPATH": str(SRC)},
        timeout=60,
    )
    return data.decode()


def focused(source: str, entrypoint: str) -> str:
    """Optimistic retrieval proxy with direct name lookup, not import resolution."""
    tree = ast.parse(source)
    definitions = {
        n.name: n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    keep: set[ast.stmt] = {
        n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))
    }
    todo = [definitions[entrypoint]]
    while todo:
        node = todo.pop()
        if node in keep:
            continue
        keep.add(node)
        todo.extend(
            definitions[n.id]
            for n in ast.walk(node)
            if isinstance(n, ast.Name) and n.id in definitions
        )
    lines = source.splitlines()
    parts = []
    for node in tree.body:
        if node in keep:
            decorators = getattr(node, "decorator_list", [])
            start = decorators[0].lineno if decorators else node.lineno
            parts.extend(lines[start - 1 : node.end_lineno])
    return "\n".join(parts)


def payloads(path: Path, entrypoint: str) -> dict[str, str]:
    source = path.read_bytes().decode()
    report = dagprism.analyze_flow_source(
        source, filename=path.name, entrypoint=entrypoint
    )
    args = (str(path), "--entrypoint", entrypoint)
    raw = cli(*args, "--format", "json")
    if raw != dumps(report) + "\n":
        raise ValueError(f"CLI/SDK mismatch for {entrypoint}")
    outputs = {
        "source": source,
        "focused": focused(source, entrypoint),
        "text": cli(*args),
        "full_json": raw,
    }
    # Older checkouts can run the same harness without the query layer.
    project = getattr(dagprism, "project_report", None)
    if project is not None:
        for view in ("summary", "graph"):
            outputs[view] = dumps(project(report, view)) + "\n"
    return outputs


def aggregate(rows: list[Record]) -> Record:
    groups: Record = {}
    for row in rows:
        group = groups.setdefault(
            row["group"], {"tokens": {}, "unknown_focused_tokens": 0}
        )
        for key, count in row["tokens"].items():
            sums = group["tokens"]
            sums[key] = sums.get(key, 0) + count
        if row["total"] is None:
            group["unknown_focused_tokens"] += row["tokens"]["focused"]
    return groups


# One tokenizer startup for the entire corpus. Treat embedded special tokens as text.
_JS = """
const fs = require('node:fs'), path = require('node:path');
const pkg = path.join(path.dirname(require.resolve('js-tiktoken')), '..', 'package.json');
const version = JSON.parse(fs.readFileSync(pkg, 'utf8')).version;
if (version !== process.argv[1]) throw Error("Expected js-tiktoken@" + process.argv[1]);
const enc = require('js-tiktoken').getEncoding(process.argv[2]);
const rows = JSON.parse(fs.readFileSync(0, 'utf8'));
for (const row of rows) {
    for (const k of Object.keys(row)) row[k] = enc.encode(row[k], [], []).length;
}
process.stdout.write(JSON.stringify(rows));
"""


def measure(examples: list[Record]) -> Record:
    cases = [
        ("upstream", row["entrypoint"], HERE / "upstream" / row["file"])
        for row in examples
    ]
    cases.extend(
        ("probe", name, SOURCE)
        for name in dict.fromkeys(c.flow for c in CASES.values())
    )
    documents = [payloads(path, name) for _, name, path in cases]
    counts = json.loads(
        subprocess.check_output(
            ["node", "-e", _JS, TOKENIZER, ENCODING],
            input=json.dumps(documents).encode(),
            timeout=120,
        )
    )
    rows = []
    for (group, name, _), doc, tokens in zip(cases, documents, counts, strict=True):
        report = json.loads(doc["full_json"])
        rows.append(
            {
                "group": group,
                "entrypoint": name,
                "status": report["status"],
                "total": report["summary"]["planned_task_invocations"],
                "tokens": tokens,
            }
        )
    return {
        "tokenizer": f"js-tiktoken@{TOKENIZER}",
        "encoding": ENCODING,
        "rows": rows,
        "groups": aggregate(rows),
    }
