"""Прогноз спроса и распределение ресурсов — сокращение задержек и нехваток.

Прогноз спроса по региону из траектории случаев (темп роста → проекция активных →
потребность в койках/кислороде). Распределение ограниченного запаса по дефициту
(минимизируем непокрытую потребность). Логистика — назначение из ближайшего склада.
Детерминированно, на агрегатах. Честно помечает неопределённость при коротком ряде.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List

from .model import Region, Depot


def _growth(cases: List[int]) -> float:
    """Оценка мультипликатора роста за шаг по последним точкам (робастно)."""
    pts = [c for c in cases if c is not None]
    if len(pts) < 2:
        return 1.0
    recent = pts[-3:] if len(pts) >= 3 else pts
    # дробная степень отрицательного основания → комплекс → краш min(); ревизии
    # счётчиков могут уходить в минус, поэтому гардим ОБА конца (code-review #5)
    if recent[0] <= 0 or recent[-1] < 0:
        return 1.0
    steps = len(recent) - 1
    return max(0.5, min(2.0, (recent[-1] / recent[0]) ** (1.0 / steps)))


def forecast_demand(region: Region, horizon: int = 7) -> Dict[str, Any]:
    """Прогноз потребности в койках/кислороде через horizon дней + статус запаса."""
    cur = region.cases[-1] if region.cases else 0
    g = _growth(region.cases)
    projected = int(round(cur * (g ** horizon)))
    beds_need = int(math.ceil(projected * region.bed_rate))
    oxy_need = int(math.ceil(projected * region.oxygen_rate))
    confidence = "low" if len(region.cases) < 4 else ("medium" if len(region.cases) < 8
                                                      else "high")
    return {"region_id": region.region_id, "current_cases": cur,
            "growth_per_day": round(g, 3), "projected_cases": projected,
            "beds_needed": beds_need, "beds_available": region.beds_available,
            "beds_gap": max(0, beds_need - region.beds_available),
            "oxygen_needed": oxy_need, "oxygen_available": region.oxygen_units,
            "oxygen_gap": max(0, oxy_need - region.oxygen_units),
            "forecast_confidence": confidence,
            "note": ("короткий ряд случаев — прогноз ориентировочный" if confidence == "low"
                     else "прогноз по темпу роста активных случаев")}


def allocate(supply: int, regions: List[Region], resource: str = "beds",
             horizon: int = 7) -> Dict[str, Any]:
    """Распределить ограниченный запас по дефициту (макс. покрытие потребности).

    Пропорционально дефициту, приоритет наибольшим разрывам. Возвращает план и
    остаточную нехватку по регионам (честно, если запаса не хватает всем)."""
    gaps = []
    for r in regions:
        fc = forecast_demand(r, horizon)
        gap = fc["beds_gap"] if resource == "beds" else fc["oxygen_gap"]
        if gap > 0:
            gaps.append({"region_id": r.region_id, "gap": gap})
    total_gap = sum(x["gap"] for x in gaps)
    plan = []
    remaining = supply
    # приоритет наибольшим разрывам; пропорционально, но не больше самого разрыва
    for x in sorted(gaps, key=lambda z: (-z["gap"], z["region_id"])):
        if remaining <= 0 or total_gap <= 0:
            give = 0
        else:
            give = min(x["gap"], remaining, int(math.floor(supply * x["gap"] / total_gap)) or
                       (1 if remaining > 0 else 0))
        remaining -= give
        plan.append({"region_id": x["region_id"], "gap": x["gap"], "allocated": give,
                     "residual_shortage": x["gap"] - give})
    # раздать остаток по убыванию остаточной нехватки
    for row in sorted(plan, key=lambda z: -z["residual_shortage"]):
        if remaining <= 0:
            break
        add = min(row["residual_shortage"], remaining)
        row["allocated"] += add
        row["residual_shortage"] -= add
        remaining -= add
    return {"resource": resource, "supply": supply,
            "total_gap": total_gap, "allocated_total": supply - remaining,
            "unmet_total": sum(r["residual_shortage"] for r in plan),
            "plan": sorted(plan, key=lambda z: (-z["allocated"], z["region_id"])),
            "note": ("запаса не хватает на весь дефицит — распределено по приоритету "
                     "разрывов" if remaining <= 0 and total_gap > supply
                     else "потребность покрыта")}


def _km(a, b):
    if None in (a.lat, a.lon, b.lat, b.lon):
        return 1e9
    r = 6371.0
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp = math.radians(b.lat - a.lat); dl = math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def route(depots: List[Depot], regions: List[Region], need: Dict[str, int]
          ) -> Dict[str, Any]:
    """Назначить поставки из ближайших складов под потребность региона (жадно)."""
    shipments = []
    stock = {d.depot_id: d.stock for d in depots}
    dmap = {d.depot_id: d for d in depots}
    for r in sorted(regions, key=lambda z: -need.get(z.region_id, 0)):
        want = need.get(r.region_id, 0)
        for d in sorted(depots, key=lambda dd: _km(dd, r)):
            if want <= 0:
                break
            give = min(want, stock[d.depot_id])
            if give > 0:
                shipments.append({"depot": d.depot_id, "region": r.region_id,
                                  "units": give, "km": round(_km(dmap[d.depot_id], r), 1)})
                stock[d.depot_id] -= give
                want -= give
    return {"shipments": shipments,
            "unfulfilled": {r.region_id: max(0, need.get(r.region_id, 0)
                            - sum(s["units"] for s in shipments if s["region"] == r.region_id))
                            for r in regions}}


__all__ = ["forecast_demand", "allocate", "route"]
