import json
import os
import subprocess
import sys
from pathlib import Path


def test_report_across_hash_seeds_without_site_packages():
    code = """
import sys
sys.path.insert(0,sys.argv[1])
from static_planner.core.model import *
from static_planner.core.analysis import analyze_graph
from static_planner.contracts.analysis import Source, dumps, to_report
nodes=tuple(WorkflowNode(n,'整理',None,'task','submitted','unconditional',Expansion('single',1)) for n in 'abc')
edges=tuple({WorkflowEdge(n,"c","data","unknown",Location(i,1)) for n in "ab" for i in (4,10)})
diagnostic=Diagnostic("LIMIT","Limit reached",tuple({"structure","identity","dependencies"}))
result=analyze_graph(WorkflowGraph("flow",(),nodes,edges),diagnostics=(diagnostic,))
report=to_report(result,Source("json","example"))
sys.stdout.buffer.write(dumps(report).encode("utf-8"))
"""
    src = str(Path(__file__).resolve().parents[1] / "src")
    outputs = [
        subprocess.check_output(
            [sys.executable, "-S", "-c", code, src],
            env={**os.environ, "PYTHONHASHSEED": str(seed), "PYTHONPATH": ""},
        )
        for seed in (1, 2, 42)
    ]
    assert len(set(outputs)) == 1
    assert json.loads(outputs[0])["graph"]["nodes"][0]["name"] == "整理"
