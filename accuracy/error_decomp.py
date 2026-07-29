"""Декомпозиция бюджета ошибки прогноза (Слой A, механизм 4-доп).

Честный интервал должен отражать ТРИ независимых источника неопределённости,
а не один. Разложение считается через тот же векторный движок
(``yes_rates_many``), поэтому дёшево:

* **σ²_scenario** — разброс доли «да» по одобренным сценариям (какое будущее
  реализуется); берётся из дисперсии ансамбля;
* **σ²_param** — чувствительность к коэффициентам продукта: доля «да» при
  ценовом и риск-множителе ±один шаг;
* **σ²_pop** — разброс по детерминированным подвыборкам популяции (какую именно
  выборку взяли).

Вспомогательные прогоны идут по детерминированному префиксу выборки (потолок
``_AUX_CAP``), чтобы не платить полную стоимость на 1,5 млн агентов.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace as _dc_replace
from typing import Any, Dict, List, Optional

import numpy as np

from ..engine.engine import yes_rates_many

_AUX_CAP = 20000          # потолок подвыборки для вспомогательных прогонов
_PARAM_STEP = 0.10        # относительный шаг возмущения коэффициентов
_POP_FOLDS = 4            # число подвыборок для σ²_pop


@dataclass
class ErrorBudget:
    sigma2_scenario: float
    sigma2_param: float
    sigma2_pop: float

    @property
    def sigma2_total(self) -> float:
        return self.sigma2_scenario + self.sigma2_param + self.sigma2_pop

    @property
    def sigma(self) -> float:
        return self.sigma2_total ** 0.5

    def to_dict(self) -> Dict[str, float]:
        return {
            "sigma2_scenario": round(self.sigma2_scenario, 6),
            "sigma2_param": round(self.sigma2_param, 6),
            "sigma2_pop": round(self.sigma2_pop, 6),
            "sigma2_total": round(self.sigma2_total, 6),
            "sigma": round(self.sigma, 5),
        }


def _yr(agents, scenario, product, irm) -> float:
    return yes_rates_many(agents, [scenario], product, irm)[0]


def error_budget(agents: List[Any], base_scenario, product,
                 income_ref_map: Optional[Dict[str, float]],
                 ensemble_spread: float) -> ErrorBudget:
    """Собрать бюджет ошибки. ``ensemble_spread`` — СКО ансамбля (σ_scenario)."""
    aux = agents[:_AUX_CAP] if len(agents) > _AUX_CAP else agents
    sig2_scen = float(ensemble_spread) ** 2

    # σ²_param — возмущаем ценовой и риск-множители на ±шаг
    variants = []
    for attr in ("kappa_p", "kappa_r"):
        for f in (1.0 + _PARAM_STEP, 1.0 - _PARAM_STEP):
            variants.append(_dc_replace(product, **{attr: getattr(product, attr) * f}))
    param_rates = [_yr(aux, base_scenario, pv, income_ref_map) for pv in variants]
    base_rate = _yr(aux, base_scenario, product, income_ref_map)
    param_all = np.asarray(param_rates + [base_rate], dtype=float)
    sig2_param = float(param_all.var())

    # σ²_pop — детерминированные подвыборки (страйдовые срезы, без случайности)
    if len(agents) >= _POP_FOLDS * 2:
        fold_rates = []
        for k in range(_POP_FOLDS):
            sub = agents[k::_POP_FOLDS]
            sub = sub[:_AUX_CAP] if len(sub) > _AUX_CAP else sub
            fold_rates.append(_yr(sub, base_scenario, product, income_ref_map))
        sig2_pop = float(np.asarray(fold_rates, dtype=float).var())
    else:
        sig2_pop = 0.0

    return ErrorBudget(sigma2_scenario=sig2_scen, sigma2_param=sig2_param,
                       sigma2_pop=sig2_pop)
