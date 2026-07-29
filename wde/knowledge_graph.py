"""Knowledge Graph (модуль 12) — граф сущностей и фактов World State.

Строит запрашиваемый граф: узлы — сущности и факты; рёбра — «источник сообщил
факт» и «факт относится к категории/сущности». Детерминированно (стабильный
порядок узлов/рёбер по id). Основа для навигации и объяснений «что с чем
связано» поверх версионированного слепка среды.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .model import WorldState, content_hash


@dataclass
class Node:
    id: str
    ntype: str                   # fact | entity | source | category
    label: str
    data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "ntype": self.ntype, "label": self.label,
                "data": self.data}


@dataclass
class Edge:
    src: str
    dst: str
    rel: str                     # reported_by | in_category | about

    def to_dict(self) -> Dict[str, Any]:
        return {"src": self.src, "dst": self.dst, "rel": self.rel}


class KnowledgeGraph:
    """Граф знаний, построенный из World State (детерминированный)."""

    def __init__(self):
        self.nodes: Dict[str, Node] = {}
        self.edges: List[Edge] = []

    def _add_node(self, node: Node) -> str:
        self.nodes.setdefault(node.id, node)
        return node.id

    def build(self, ws: WorldState) -> "KnowledgeGraph":
        for f in ws.facts:
            fid = "f_" + content_hash(f.key, f.source_key)[:14]
            self._add_node(Node(fid, "fact", f.key,
                                {"value": f.value, "unit": f.unit,
                                 "published": f.published}))
            if f.source_key:
                sid = "s_" + content_hash(f.source_key)[:14]
                self._add_node(Node(sid, "source", f.source_key))
                self.edges.append(Edge(fid, sid, "reported_by"))
            if f.category:
                cid = "c_" + content_hash(f.category)[:14]
                self._add_node(Node(cid, "category", f.category))
                self.edges.append(Edge(fid, cid, "in_category"))
        for e in ws.entities:
            self._add_node(Node(e.id, "entity", e.name, dict(e.attributes)))
        # детерминированный порядок рёбер
        self.edges.sort(key=lambda x: (x.src, x.dst, x.rel))
        return self

    def neighbors(self, node_id: str) -> List[str]:
        out = set()
        for e in self.edges:
            if e.src == node_id:
                out.add(e.dst)
            elif e.dst == node_id:
                out.add(e.src)
        return sorted(out)

    def facts_by_category(self, category: str) -> List[Node]:
        cid = "c_" + content_hash(category)[:14]
        fids = [e.src for e in self.edges if e.dst == cid and e.rel == "in_category"]
        return [self.nodes[f] for f in sorted(set(fids)) if f in self.nodes]

    def to_dict(self) -> Dict[str, Any]:
        return {"nodes": [self.nodes[k].to_dict() for k in sorted(self.nodes)],
                "edges": [e.to_dict() for e in self.edges],
                "n_nodes": len(self.nodes), "n_edges": len(self.edges)}
