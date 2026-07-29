# -*- coding: utf-8 -*-
"""Транспортная сеть для безопасной маршрутизации гражданских (движок Yahwe в Iki).

Узлы — города/хабы/склады/убежища; рёбра — участки пути с длиной, пропускной
способностью и **риском** ``risk ∈ [0,1)`` (вероятность, что участок опасен/
перекрыт/повреждён). ``risk`` близко к 1 → участок почти непроходим для гражданских.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class Node:
    id: str
    name: str = ""
    kind: str = "city"        # city | hub | depot | shelter
    pop: float = 0.0


@dataclass
class Edge:
    u: str
    v: str
    dist: float               # длина участка (км/минуты — единицы согласованы)
    risk: float = 0.0         # [0,1): вероятность опасности/перекрытия
    capacity: float = 1e9

    def clamped_risk(self) -> float:
        # 1.0 сделал бы участок непроходимым (−ln 0 = ∞); держим строго < 1
        return min(max(self.risk, 0.0), 0.999999)


class Network:
    """Ориентированная сеть; ``add_edge(..., bidir=True)`` кладёт оба направления."""

    def __init__(self) -> None:
        self.nodes: Dict[str, Node] = {}
        self.adj: Dict[str, List[Edge]] = {}

    def add_node(self, id: str, name: str = "", *, kind: str = "city",
                 pop: float = 0.0) -> Node:
        node = Node(id, name or id, kind=kind, pop=pop)
        self.nodes[id] = node
        self.adj.setdefault(id, [])
        return node

    def add_edge(self, u: str, v: str, dist: float, *, risk: float = 0.0,
                 capacity: float = 1e9, bidir: bool = True) -> None:
        for a in (u, v):
            if a not in self.nodes:
                self.add_node(a)
        self.adj[u].append(Edge(u, v, dist, risk, capacity))
        if bidir:
            self.adj[v].append(Edge(v, u, dist, risk, capacity))

    def neighbors(self, u: str) -> List[Edge]:
        return self.adj.get(u, [])

    def edge(self, u: str, v: str) -> Edge:
        for e in self.adj.get(u, []):
            if e.v == v:
                return e
        raise KeyError(f"нет ребра {u}->{v}")


def network_from_dict(d: Dict[str, Any]) -> Network:
    """Собрать сеть из JSON: ``{nodes:[{id,name,kind}], edges:[{u,v,dist,risk}]}``."""
    net = Network()
    for n in d.get("nodes", []):
        net.add_node(str(n["id"]), str(n.get("name", "")),
                     kind=str(n.get("kind", "city")), pop=float(n.get("pop", 0.0)))
    for e in d.get("edges", []):
        net.add_edge(str(e["u"]), str(e["v"]), float(e.get("dist", 1.0)),
                     risk=float(e.get("risk", 0.0)),
                     capacity=float(e.get("capacity", 1e9)),
                     bidir=bool(e.get("bidir", True)))
    return net


def sample_network() -> Network:
    """Демо-сеть с опасным коридором — чтобы движок можно было показать без реальных
    данных о дорогах и угрозах (их подключают по контракту: открытые сейчас,
    закрытые спутник/разведка — через суверенный контур)."""
    g = Network()
    g.add_node("DEPOT", "Склад-хаб", kind="depot")
    g.add_node("A", "Узел А")
    g.add_node("B", "Узел Б")
    g.add_node("C", "Узел В")
    g.add_node("TARGET", "Город-получатель", kind="shelter", pop=120000)
    g.add_edge("DEPOT", "A", 40, risk=0.02)
    g.add_edge("A", "TARGET", 45, risk=0.55)          # короткий, но опасный участок
    g.add_edge("DEPOT", "B", 60, risk=0.03)
    g.add_edge("B", "C", 55, risk=0.04)
    g.add_edge("C", "TARGET", 50, risk=0.05)          # длиннее, но безопасно
    g.add_edge("A", "C", 70, risk=0.10)               # перемычка
    return g


__all__ = ["Node", "Edge", "Network", "network_from_dict", "sample_network"]
