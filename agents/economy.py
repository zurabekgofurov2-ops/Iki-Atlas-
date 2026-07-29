"""Экономика — гетерогенная популяция сущностей + симуляция сценария по всем типам.

Решение политики распространяется через типы (ровно как каскад «Мозга», но над
реальными сущностями): фирмы реагируют первыми и эмитят сигнал занятости →
связанные люди отвечают движком с поправкой на занятость → домохозяйства
агрегируют своих членов под бюджетом. Прочие типы (фонды/техника/продукты) реагируют
на те же руты. Итог — экономико-масштабный отклик, разложенный по видам.

Детерминированно. «Человек» считается верифицированным движком; прочие — приорами.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace as _dc_replace
from typing import Any, Callable, Dict, List, Optional

from ..causal import graph
from .base import Entity, EntityResponse, respond


class Economy:
    """Смешанная популяция типизированных сущностей со связями."""

    def __init__(self, entities: List[Entity]):
        self.entities = list(entities)
        self.by_eid: Dict[str, Entity] = {e.eid: e for e in self.entities}

    def _by_kind(self, kind: str) -> List[Entity]:
        return [e for e in self.entities if e.kind == kind]

    def simulate(self, scenario, product,
                 income_ref_map: Optional[Dict[str, float]] = None,
                 roots: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
        """Прогнать сценарий по всей экономике с кросс-типовой пропагацией."""
        rv = graph.reference_vector()
        pc = getattr(scenario, "price_change", None)
        if pc is not None:
            rv["price_change"] = float(pc)
        if roots:                       # явная политика (roots) выигрывает у сценария
            rv.update({k: float(v) for k, v in roots.items()})
        payment = float(getattr(scenario, "payment", 0.0) or 0.0)

        scen_dict = scenario.to_engine_dict() if hasattr(scenario, "to_engine_dict") else {}
        p_dict = product.to_engine_dict() if hasattr(product, "to_engine_dict") else {}
        responses = self._run_phases(rv, scen_dict, p_dict, payment, income_ref_map)
        return self._aggregate(responses)

    def eval_world(self, base_scenario, base_product,
                   root_values: Dict[str, float],
                   metric_fn: Optional[Callable[[Dict[str, Any]], float]] = None,
                   income_ref_map: Optional[Dict[str, float]] = None,
                   trust0: float = 0.5) -> float:
        """do-оператор на всю гетерогенную экономику (как ``causal.graph.eval_world``,
        но сведение — по ЛЮБОЙ зарегистрированной метрике, не только доле «да»
        одного движка).

        В отличие от ``simulate()``, здесь корни РЕКАЛИБРУЮТ продукт/сценарий
        (та же калибровка и те же рыночные overrides, что в ``graph.eval_world``)
        — поэтому рыночные руты (доверие/настроение/конкурент) реально доходят
        до всех типов сущностей, а не только тех, что читают их по имени в
        ``kinds.py``. ``simulate()`` этим намеренно не затронут — старое
        поведение (и его тесты) не меняются ни на бит."""
        from ..engine.calibration import calibrate_product, _INFLATION_ANCHOR, _RATE_ANCHOR

        rv = graph.reference_vector()
        rv.update({k: float(v) for k, v in root_values.items()})
        macro = {"central_bank.inflation_rate": rv.get(
                     "central_bank.inflation_rate", _INFLATION_ANCHOR),
                 "central_bank.policy_rate": rv.get(
                     "central_bank.policy_rate", _RATE_ANCHOR)}
        product_star, _ = calibrate_product(base_product, macro)
        ov = graph._overrides_from_market(rv, trust0)
        scenario = _dc_replace(
            base_scenario,
            price_change=rv.get("price_change",
                                getattr(base_scenario, "price_change", 0.0)),
            substitutes=ov["substitutes"], a0_shift=ov["a0_shift"])
        payment = float(getattr(scenario, "payment", 0.0) or 0.0)
        scen_dict = scenario.to_engine_dict()
        p_dict = product_star.to_engine_dict()
        responses = self._run_phases(rv, scen_dict, p_dict, payment, income_ref_map)
        agg = self._aggregate(responses)
        return float(metric_fn(agg)) if metric_fn is not None else float(agg["economy_index"])

    def _run_phases(self, rv: Dict[str, float], scen_dict: Dict[str, Any],
                    p_dict: Dict[str, Any], payment: float,
                    income_ref_map: Optional[Dict[str, float]]
                    ) -> Dict[str, EntityResponse]:
        """Три фазы кросс-типовой пропагации политики (тело бывшего simulate(),
        вынесено, чтобы ``eval_world`` переиспользовал ТУ ЖЕ пропагацию с
        перекалиброванными rv/scen_dict/p_dict)."""
        ctx = {"roots": rv, "scen": scen_dict, "product": p_dict,
               "irm": income_ref_map, "payment": payment,
               "economy": self, "employment_signal": {}, "member_prop": {}}

        responses: Dict[str, EntityResponse] = {}

        # Фаза 1: фирмы/фонды/техника/продукты/организации (независимы) + сбор занятости
        emp_signal: Dict[str, float] = defaultdict(float)
        for kind in ("firm", "fund", "asset", "product", "organization"):
            for e in self._by_kind(kind):
                r = respond(e, ctx)
                responses[e.eid] = r
                if kind == "firm":
                    for (rel, target) in e.links:
                        if rel == "employs":
                            emp_signal[target] += r.emits.get("employment", 0.0)
        ctx["employment_signal"] = dict(emp_signal)

        # Фаза 2: люди (движок) с поправкой на занятость
        member_prop: Dict[str, float] = {}
        for e in self._by_kind("person"):
            r = respond(e, ctx)
            responses[e.eid] = r
            member_prop[e.eid] = r.propensity
        ctx["member_prop"] = member_prop

        # Фаза 3: домохозяйства агрегируют членов
        for e in self._by_kind("household"):
            responses[e.eid] = respond(e, ctx)

        return responses

    def _aggregate(self, responses: Dict[str, EntityResponse]) -> Dict[str, Any]:
        by_kind: Dict[str, Dict[str, Any]] = {}
        for kind in sorted({e.kind for e in self.entities}):
            rs = [responses[e.eid] for e in self._by_kind(kind)
                  if e.eid in responses]
            if not rs:
                continue
            n = len(rs)
            by_kind[kind] = {
                "n": n,
                "mean_propensity": round(sum(r.propensity for r in rs) / n, 6),
                "adopt_rate": round(sum(1 for r in rs if r.adopt) / n, 6),
            }
        # экономический индекс — средневзвешенная склонность людей+домохозяйств
        weights = {"person": 1.0, "household": 1.5, "firm": 1.2, "fund": 0.8,
                   "asset": 0.6, "product": 0.6, "organization": 0.5}
        num = den = 0.0
        for kind, agg in by_kind.items():
            w = weights.get(kind, 1.0) * agg["n"]
            num += w * agg["mean_propensity"]
            den += w
        econ_index = round(num / den, 6) if den else 0.0
        return {
            "n_entities": len(self.entities),
            "by_kind": by_kind,
            "economy_index": econ_index,
            "note": ("экономико-масштабный отклик по видам: люди — движком, прочие — "
                     "приорами; политика прошла через типы (фирма→занятость→люди→ДХ)"),
        }


#: реестр метрик для Economy.eval_world — новый домен подключается одной строкой
#: (лямбда над агрегатом _aggregate), без новой модели/движка
METRIC_REGISTRY: Dict[str, Callable[[Dict[str, Any]], float]] = {
    "economy_index": lambda agg: agg["economy_index"],
    "person_adopt_rate": lambda agg: agg["by_kind"].get("person", {}).get("adopt_rate", 0.0),
    "household_adopt_rate": lambda agg: agg["by_kind"].get("household", {}).get("adopt_rate", 0.0),
}

__all__ = ["Economy", "METRIC_REGISTRY"]
