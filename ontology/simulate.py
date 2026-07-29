"""Дефолтный симулятор действий — движок + каскад «Мозга».

Связывает действие онтологии (``UpdateForecast``/``OptimizePortfolio``) с реальной
симуляцией: строит детерминированную популяцию, гоняет ``brain.build_brain_report``
и возвращает компактный прогноз (движок + интегрированное слияние + верхняя цепочка
каскада). Тяжёлое (популяция) — поэтому кэшируется на прогон; тесты подставляют
лёгкий стаб. Требует ``IKI_BRAIN`` (иначе каскад/слияние недоступны).
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class EngineSimulator:
    """Симулятор на движке+«Мозге» (кэш популяции по geo)."""

    def __init__(self, n: int = 2000, seed: int = 3,
                 default_geo: str = "UZ", default_product: str = "consumer_credit"):
        self.n = n
        self.seed = seed
        self.default_geo = default_geo
        self.default_product = default_product
        self._cache: Dict[str, Any] = {}

    def _pop(self, geo: str):
        if geo not in self._cache:
            from ..geo import get_geography
            from ..population.generator import generate_population
            g = get_geography(geo)
            irm = {r: info[1] for r, info in g.regions.items()}
            agents = generate_population(g, self.n, self.seed)
            self._cache[geo] = (agents, irm)
        return self._cache[geo]

    def __call__(self, roots: Dict[str, float],
                 meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        meta = meta or {}
        geo = meta.get("geo") or self.default_geo
        product_ref = meta.get("product_ref") or self.default_product
        from ..engine.products import get_product
        from ..models import Scenario
        from ..brain import build_brain_report

        agents, irm = self._pop(geo)
        prod = get_product(product_ref)
        pc = float(roots.get("price_change", 0.0))
        scen = Scenario(product=prod.family, product_ref=product_ref,
                        price_change=pc, payment=1300000, price=6000000)
        rep = build_brain_report(agents, scen, prod, irm, roots=roots,
                                 geo=geo, product_ref=product_ref)
        u = rep.get("unified", {})
        casc = rep.get("cascade", {})
        chains = casc.get("chains", [])
        top = None
        if chains:
            c0 = chains[0]
            top = " → ".join([c0["hops"][0]["from"]]
                             + [h["to"] for h in c0["hops"]]) + \
                f"  ({c0['final_direction']})"
        return {
            "forecast_engine": u.get("forecast_engine"),
            "forecast_integrated": u.get("forecast_integrated",
                                         u.get("forecast_engine")),
            "consensus": rep.get("lenses", {}).get("consensus_direction"),
            "contradiction": u.get("contradiction"),
            "confidence_shift": u.get("confidence_shift"),
            "top_chain": top,
            "reached_yes_rate": casc.get("reached_yes_rate"),
        }


__all__ = ["EngineSimulator"]
