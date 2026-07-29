"""Конформный интервал (Слой B, механизм 5) — гарантия покрытия на конечной выборке.

Разрешение противоречия «холодного старта»: пока журнал прогноз↔факт пуст,
модель НЕ схлопывает интервал в точку и НЕ выдумывает — она возвращает ``None``,
и вызывающий берёт сырой интервал ансамбля Слоя A. Как только исходы накопятся,
конформная поправка даёт дистрибуционно-свободную гарантию покрытия 1−α:
точка — из ансамбля/движка, ширина — из фактических ошибок прошлого.

Полуширина = (1−α)-квантиль остатков |факт − прогноз| с конечно-выборочной
поправкой ⌈(n+1)(1−α)⌉/n, глобально и по страте (гео × продукт × класс).
Детерминированно.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

_MIN_STRATUM = 10        # меньше наблюдений — страта не используется, берём глобально


@dataclass
class ConformalModel:
    alpha: float
    q_global: float
    n: int
    q_by_stratum: Dict[str, float] = field(default_factory=dict)
    n_by_stratum: Dict[str, int] = field(default_factory=dict)

    def half_width(self, stratum: Optional[str] = None) -> float:
        if stratum and self.n_by_stratum.get(stratum, 0) >= _MIN_STRATUM:
            return self.q_by_stratum[stratum]
        return self.q_global

    def to_dict(self) -> Dict[str, Any]:
        return {
            "alpha": self.alpha, "q_global": round(self.q_global, 4),
            "n": self.n, "coverage_target": round(1 - self.alpha, 3),
            "strata": {k: round(v, 4) for k, v in self.q_by_stratum.items()},
        }


def _finite_sample_quantile(residuals: np.ndarray, alpha: float) -> float:
    """Конформный (1−α)-квантиль с поправкой ⌈(n+1)(1−α)⌉/n."""
    n = len(residuals)
    if n == 0:
        return 0.0
    r = np.sort(residuals)
    k = math.ceil((n + 1) * (1 - alpha))
    if k >= n:
        return float(r[-1])
    return float(r[k - 1])


def fit(pairs: List[Tuple[float, float, str]], alpha: float = 0.2
        ) -> Optional[ConformalModel]:
    """Обучить конформную модель по парам (прогноз, факт, страта).

    ``None`` при пустом входе → холодный старт берёт интервал ансамбля.
    """
    if not pairs:
        return None
    resid = np.array([abs(actual - pred) for pred, actual, _ in pairs], dtype=float)
    q_global = _finite_sample_quantile(resid, alpha)

    by: Dict[str, List[float]] = {}
    for pred, actual, stratum in pairs:
        by.setdefault(stratum, []).append(abs(actual - pred))
    q_by = {}
    n_by = {}
    for stratum, rs in by.items():
        n_by[stratum] = len(rs)
        if len(rs) >= _MIN_STRATUM:
            q_by[stratum] = _finite_sample_quantile(np.asarray(rs, dtype=float), alpha)
    return ConformalModel(alpha=alpha, q_global=q_global, n=len(pairs),
                          q_by_stratum=q_by, n_by_stratum=n_by)


def fit_from_store(store, geo: str, product_ref: Optional[str] = None,
                   alpha: float = 0.2) -> Optional[ConformalModel]:
    """Собрать пары из журнала прогноз↔факт (:class:`DecisionStore`) и обучить."""
    try:
        joined = store.load_pairs(geo, product_ref=product_ref)
    except Exception:
        return None
    pairs: List[Tuple[float, float, str]] = []
    for fc, oc in joined:
        # equilibrium_yes_rate — всегда заполненный float (в т.ч. валидный 0.0),
        # поэтому явная проверка на None, а не truthiness (0.0 не falsy-подмена).
        pred = (fc.equilibrium_yes_rate if fc.equilibrium_yes_rate is not None
                else fc.base_yes_rate)
        pairs.append((float(pred), float(oc.actual_yes_rate), fc.decision_class))
    return fit(pairs, alpha)
