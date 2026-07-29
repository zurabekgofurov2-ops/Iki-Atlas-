"""Причинно-структурный ансамбль (Слой A, механизм 3).

Сегодня весь прогноз висит на одном сценарии. Ансамбль усредняет долю «да» по
всем одобренным Алгоритмом 10 сценариям с весами по надёжности источников
(:mod:`reliability`): дисперсия точечной оценки режется структурно, с первого
прогона, без истории.

Ключ к производительности (инвариант 5): все сценарии считаются ОДНИМ вызовом
``engine.yes_rates_many`` — массивы агентов строятся один раз и переиспользуются
(без квадратичности по агентам×сценариям).

Выдаёт взвешенную точечную оценку, взвешенные квантили 5/50/95 (сырой честный
интервал, опора холодного старта для conformal) и разброс.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

from ..engine.engine import yes_rates_many


@dataclass
class EnsembleResult:
    """Итог ансамбля по одобренным сценариям."""

    point: float                          # взвешенная средняя доля «да»
    low: float                            # взвешенный квантиль 5%
    median: float                         # взвешенный квантиль 50%
    high: float                           # взвешенный квантиль 95%
    spread: float                         # взвешенное СКО по сценариям
    n_scenarios: int
    per_scenario: List[float] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "point": round(self.point, 4),
            "interval_raw": [round(self.low, 4), round(self.high, 4)],
            "median": round(self.median, 4),
            "spread": round(self.spread, 4),
            "n_scenarios": self.n_scenarios,
        }


def _weighted_quantile(values: np.ndarray, weights: np.ndarray,
                       q: float) -> float:
    """Взвешенный квантиль (детерминированно, по сортировке значений)."""
    order = np.argsort(values, kind="stable")
    v = values[order]
    w = weights[order]
    cum = np.cumsum(w)
    if cum[-1] <= 0:
        return float(np.median(values)) if len(values) else 0.0
    cutoff = q * cum[-1]
    idx = int(np.searchsorted(cum, cutoff, side="left"))
    idx = min(max(idx, 0), len(v) - 1)
    return float(v[idx])


def run_ensemble(agents, approved_drafts: List[Any], weights: List[float],
                 product, income_ref_map: Optional[Dict[str, float]] = None
                 ) -> Optional[EnsembleResult]:
    """Ансамбль долей «да» по одобренным сценариям (взвешенно). None — если
    сценариев нет (методология тогда опирается на базовый прогноз)."""
    scenarios = [d.scenario for d in approved_drafts]
    if not scenarios:
        return None
    rates = yes_rates_many(agents, scenarios, product, income_ref_map)
    v = np.asarray(rates, dtype=float)
    w = np.asarray(weights, dtype=float) if weights else np.ones(len(v))
    if w.sum() <= 0:
        w = np.ones(len(v))
    w = w / w.sum()
    point = float(np.dot(v, w))
    var = float(np.dot(w, (v - point) ** 2))
    spread = var ** 0.5
    return EnsembleResult(
        point=point,
        low=_weighted_quantile(v, w, 0.05),
        median=_weighted_quantile(v, w, 0.50),
        high=_weighted_quantile(v, w, 0.95),
        spread=spread, n_scenarios=len(v), per_scenario=[float(x) for x in v])
