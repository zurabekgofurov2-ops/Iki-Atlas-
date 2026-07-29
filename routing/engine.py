# -*- coding: utf-8 -*-
"""Безопасная маршрутизация гражданских: быстрый / безопасный / устойчивый путь.

Ключевая идея: риск участка — независимая вероятность беды, а вероятность пройти
маршрут целым = произведение ``∏(1 − risk_e)``. Максимизировать её = минимизировать
``Σ −ln(1 − risk_e)``. Поэтому «самый безопасный путь» — Дейкстра по весу
``−ln(1 − risk)``, а не по длине. Так гуманитарная поставка/эвакуация обходит
опасные коридоры, даже если крюк длиннее.

Все функции возвращают ``(path, report)``; ``path`` — список id узлов (пустой, если
цель недостижима).
"""

from __future__ import annotations

import heapq
import math
from typing import Callable, Dict, List, Tuple

from .graph import Edge, Network
from .risk_model import RiskModel

WeightFn = Callable[[Edge], float]


def _dijkstra(net: Network, src: str, dst: str, weight: WeightFn) -> List[str]:
    if src not in net.nodes or dst not in net.nodes:
        return []
    dist: Dict[str, float] = {src: 0.0}
    prev: Dict[str, str] = {}
    pq: List[Tuple[float, str]] = [(0.0, src)]
    seen = set()
    while pq:
        d, u = heapq.heappop(pq)
        if u in seen:
            continue
        seen.add(u)
        if u == dst:
            break
        for e in net.neighbors(u):
            w = weight(e)
            if w == float("inf"):
                continue
            nd = d + w
            if nd < dist.get(e.v, float("inf")):
                dist[e.v] = nd
                prev[e.v] = u
                heapq.heappush(pq, (nd, e.v))
    if dst not in dist:
        return []
    path = [dst]
    while path[-1] != src:
        path.append(prev[path[-1]])
    path.reverse()
    return path


def _risk_weight(e: Edge) -> float:
    return -math.log(1.0 - e.clamped_risk())


def route_report(net: Network, path: List[str]) -> Dict[str, float]:
    """Сводка по маршруту: длина, вероятность пройти целым, худший участок, hop."""
    if not path or len(path) < 2:
        return {"reachable": bool(path), "dist": 0.0, "survival": 1.0,
                "max_risk": 0.0, "hops": 0}
    total = 0.0
    survival = 1.0
    max_risk = 0.0
    for u, v in zip(path, path[1:]):
        e = net.edge(u, v)
        total += e.dist
        survival *= (1.0 - e.clamped_risk())
        max_risk = max(max_risk, e.clamped_risk())
    return {"reachable": True, "dist": round(total, 3),
            "survival": round(survival, 6), "max_risk": round(max_risk, 6),
            "hops": len(path) - 1}


def fastest_path(net: Network, src: str, dst: str) -> Tuple[List[str], Dict[str, float]]:
    """Кратчайший по расстоянию (риск игнорируется) — эталон для сравнения."""
    p = _dijkstra(net, src, dst, lambda e: e.dist)
    return p, route_report(net, p)


def safest_path(net: Network, src: str, dst: str) -> Tuple[List[str], Dict[str, float]]:
    """Максимум вероятности пройти целым: вес ``−ln(1−risk)``."""
    p = _dijkstra(net, src, dst, _risk_weight)
    return p, route_report(net, p)


def balanced_path(net: Network, src: str, dst: str, *, caution: float = 1.0
                  ) -> Tuple[List[str], Dict[str, float]]:
    """Компромисс длина↔риск. ``caution`` — во сколько «километров» ценится риск."""
    scale = max((net.neighbors(n)[0].dist for n in net.nodes if net.neighbors(n)),
                default=1.0)
    p = _dijkstra(net, src, dst,
                  lambda e: e.dist + caution * scale * _risk_weight(e))
    return p, route_report(net, p)


def k_safe_routes(net: Network, src: str, dst: str, *, k: int = 3,
                  penalty: float = 2.0
                  ) -> List[Tuple[List[str], Dict[str, float]]]:
    """До ``k`` РАЗНЫХ безопасных маршрутов — на случай перекрытия основного.

    Находит самый безопасный, штрафует его рёбра и ищет следующий. Устойчивость:
    если один коридор отрезан, есть запасной.
    """
    used_pen: Dict[Tuple[str, str], float] = {}

    def weight(e: Edge) -> float:
        base = _risk_weight(e)
        mult = used_pen.get((e.u, e.v), 1.0)
        return base * mult + (mult - 1.0) * 0.5

    routes: List[Tuple[List[str], Dict[str, float]]] = []
    seen_paths = set()
    for _ in range(k):
        p = _dijkstra(net, src, dst, weight)
        if not p or tuple(p) in seen_paths:
            break
        seen_paths.add(tuple(p))
        routes.append((p, route_report(net, p)))
        for u, v in zip(p, p[1:]):
            used_pen[(u, v)] = used_pen.get((u, v), 1.0) * penalty
            used_pen[(v, u)] = used_pen.get((v, u), 1.0) * penalty
    return routes


def plan_safe_delivery(net: Network, src: str, dst: str, *, k: int = 3,
                       risk_model: "RiskModel | None" = None
                       ) -> Dict[str, object]:
    """Полный план: быстрый vs безопасный vs сбалансированный + запасные маршруты.

    ``risk_model`` — необязательно: если передан, риск на рёбрах ПЕРЕЗАПИСЫВАЕТСЯ
    его прогнозом перед расчётом, а в вывод честно попадает ``risk_source``
    (``"model:<trained_on>"``); без него — риск как задан на сети, ``"manual"``.
    """
    if risk_model is not None:
        risk_model.apply(net)
    fp, fr = fastest_path(net, src, dst)
    sp, sr = safest_path(net, src, dst)
    bp, br = balanced_path(net, src, dst)
    alts = k_safe_routes(net, src, dst, k=k)
    return {
        "src": src, "dst": dst,
        "risk_source": risk_model.label() if risk_model is not None else "manual",
        "fastest": {"path": fp, **fr},
        "safest": {"path": sp, **sr},
        "balanced": {"path": bp, **br},
        "alternatives": [{"path": p, **rep} for p, rep in alts],
        "note": "«Безопасный» максимизирует шанс пройти целым (обходит опасные "
                "участки), даже если длиннее «быстрого». Запасные — на случай "
                "перекрытия основного коридора.",
    }


__all__ = ["fastest_path", "safest_path", "balanced_path", "k_safe_routes",
           "route_report", "plan_safe_delivery"]
