"""Доказательный синтетический стенд (Слой B, доказательность).

Превращает тезис точности из декларации в воспроизводимый офлайн-эксперимент —
БЕЗ единого реального факта. На множестве синтетических рынков с известным
«истинным» исходом сравнивает две модели:

* **статичная** — одношаговая оценка (как раньше);
* **реактивная** — равновесие после ответа рынка (Фаза 1) + честный интервал.

«Истина» рынка — равновесие при СКРЫТЫХ от предсказателя параметрах реакции
(перебалансированный ``MarketConfig``). Предсказатель их не знает и берёт
дефолт. Стенд показывает: статичная модель систематически ЗАВЫШАЕТ спрос
(положительное смещение), а реактивная — близка к истине даже с неточным
конфигом; калиброванный интервал покрывает истину около целевой доли.

Полностью детерминирован от seed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Any, Dict, List

import numpy as np


@dataclass
class SyntheticTruthReport:
    seed: int
    n_markets: int
    bias_static: float
    bias_reactive: float
    bias_removed: float
    mape_static: float
    mape_reactive: float
    empirical_coverage: float
    target_coverage: float
    per_market: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seed": self.seed, "n_markets": self.n_markets,
            "bias_static": round(self.bias_static, 4),
            "bias_reactive": round(self.bias_reactive, 4),
            "bias_removed": round(self.bias_removed, 4),
            "mape_static": round(self.mape_static, 4),
            "mape_reactive": round(self.mape_reactive, 4),
            "empirical_coverage": round(self.empirical_coverage, 3),
            "target_coverage": round(self.target_coverage, 3),
            "verdict": ("реактив снимает завышение статики"
                        if abs(self.bias_reactive) < abs(self.bias_static)
                        else "смещение не снято"),
        }


def run_synthetic_truth(seed: int = 0, n_markets: int = 6,
                        n_agents: int = 3500, geo: str = "UZ",
                        alpha: float = 0.2) -> SyntheticTruthReport:
    """Прогнать стенд и вернуть измеримый отчёт (детерминированно от seed)."""
    from ..geo import get_geography
    from ..population.generator import generate_population
    from ..engine.social import build_graph
    from ..engine.products import get_product
    from ..engine.vector import build_arrays, _components
    from ..engine.market_models import MarketConfig
    from ..engine.reactive import simulate_reactive, firms_from_intake
    from ..models import Scenario
    from .error_decomp import error_budget

    geo_p = get_geography(geo)
    product = get_product("consumer_credit")
    irm = {r: info[1] for r, info in geo_p.regions.items()}
    z = NormalDist().inv_cdf(1.0 - alpha / 2.0)

    statics, preds, truths, covered = [], [], [], []
    per_market: List[Dict[str, Any]] = []

    for m in range(n_markets):
        agents = generate_population(geo_p, n_agents, seed + m)
        graph = build_graph(agents, 0)
        dp = 0.03 + 0.01 * (m % 4)              # ход решения по рынкам
        scen = Scenario(product=product.family, product_ref="consumer_credit",
                        description=f"рынок {m}", price_change=dp,
                        payment=1_200_000 + 100_000 * (m % 3), price=6_000_000)
        numeric = {"central_bank.inflation_rate": 0.08 + 0.01 * (m % 3),
                   "central_bank.policy_rate": 0.12,
                   "market.competitor_rate_rel": 1.0}

        # статичный одношаговый прогноз (как раньше)
        A = build_arrays(agents, product.to_engine_dict(), irm)
        V = _components(A, scen.to_engine_dict(), product.to_engine_dict())[-1]
        static_pred = float((V >= 0).mean())

        # «истина» — равновесие при скрытых (перебалансированных) параметрах
        true_cfg = MarketConfig(step=0.6, mu=0.20 + 0.05 * ((m % 3) - 1),
                                gamma=1.2 + 0.1 * (m % 2), kappa_sent=1.7)
        st, fm, rg = firms_from_intake(numeric, [], product, scen, true_cfg,
                                       reactive_on=True)
        truth = simulate_reactive(agents, scen, product, st, fm, rg, true_cfg,
                                  irm, graph=graph, seed=0).equilibrium_demand

        # предсказатель — реактив с ДЕФОЛТНЫМ конфигом (истинных не знает)
        def_cfg = MarketConfig()
        st2, fm2, rg2 = firms_from_intake(numeric, [], product, scen, def_cfg,
                                          reactive_on=True)
        pred = simulate_reactive(agents, scen, product, st2, fm2, rg2, def_cfg,
                                 irm, graph=graph, seed=0).equilibrium_demand

        # честный интервал вокруг реактивного прогноза (холодный старт)
        budget = error_budget(agents, scen, product, irm, ensemble_spread=0.0)
        hw = max(z * budget.sigma, 0.015)
        lo, hi = pred - hw, pred + hw
        inside = lo <= truth <= hi

        statics.append(static_pred); preds.append(pred); truths.append(truth)
        covered.append(1.0 if inside else 0.0)
        per_market.append({"market": m, "static": round(static_pred, 4),
                           "reactive": round(pred, 4), "truth": round(truth, 4),
                           "in_interval": bool(inside)})

    s = np.asarray(statics); pr = np.asarray(preds); tr = np.asarray(truths)
    denom = np.where(np.abs(tr) < 1e-9, 1e-9, np.abs(tr))
    return SyntheticTruthReport(
        seed=seed, n_markets=n_markets,
        bias_static=float(np.mean(s - tr)),
        bias_reactive=float(np.mean(pr - tr)),
        bias_removed=float(abs(np.mean(s - tr)) - abs(np.mean(pr - tr))),
        mape_static=float(np.mean(np.abs(s - tr) / denom)),
        mape_reactive=float(np.mean(np.abs(pr - tr) / denom)),
        empirical_coverage=float(np.mean(covered)),
        target_coverage=1.0 - alpha, per_market=per_market)
