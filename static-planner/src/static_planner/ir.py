from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TaskNode:
    node_id: str
    task_name: str
    op_type: str
    deps: list[str] = field(default_factory=list)
    label: str = ""


@dataclass
class GraphIR:
    flow_name: str
    nodes: list[TaskNode]

    def as_manifest(self) -> dict:
        edges = []
        for node in self.nodes:
            for dep in node.deps:
                edges.append({"from": dep, "to": node.node_id})
        return {
            "flow_name": self.flow_name,
            "nodes": [
                {
                    "node_id": n.node_id,
                    "task_name": n.task_name,
                    "op_type": n.op_type,
                    "deps": list(n.deps),
                    "label": n.label,
                }
                for n in self.nodes
            ],
            "edges": edges,
        }
