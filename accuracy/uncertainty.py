"""Сборка честного интервала и оркестратор методологии точности (Слой A+B).

``assess`` — единственная точка, которую зовёт пайплайн под флагом ``accuracy``.
Она собирает веса источников, ансамбль, бюджет ошибки, режим и конформную
поправку в один результат: реальная точка прогноза (из движка) + честная
ШИРИНА неопределённости.

Точка НЕ подменяется — интервал центрируется на прогнозе движка/равновесия.
Ширина = z·σ из полного бюджета ошибки, расширенная при смене режима; при
наличии истории — конформная полуширина (гарантия покрытия). При пустом журнале
интервал не схлопывается: работает бюджет ошибки Слоя A.
"""

from __future__ import annotations

from statistics import NormalDist
from typing import Any, Dict, List, Optional

from . import conformal, ensemble as _ensemble, error_decomp, regime as _regime, \
    reliability

_HALFWIDTH_FLOOR = 0.015     # интервал никогда не уже этого (честность)


def _z(alpha: float) -> float:
    return NormalDist().inv_cdf(1.0 - alpha / 2.0)


def calibrated_interval(point: float, budget, regime_res,
                        conformal_model=None, stratum: Optional[str] = None,
                        ens_spread: float = 0.0, alpha: float = 0.2
                        ) -> Dict[str, Any]:
    """Собрать интервал вокруг реальной точки прогноза ``point``."""
    if conformal_model is not None:
        hw = conformal_model.half_width(stratum)
        method = "conformal"
    else:
        hw = _z(alpha) * budget.sigma
        method = "ensemble+budget"
    hw = hw * regime_res.widen_factor
    hw = max(hw, _HALFWIDTH_FLOOR)
    low = max(0.0, point - hw)
    high = min(1.0, point + hw)
    return {
        "point": round(point, 4),
        "low": round(low, 4),
        "high": round(high, 4),
        "half_width": round(hw, 4),
        "method": method,
        "alpha": alpha,
        "coverage_target": round(1 - alpha, 3),
        "regime_widen": round(regime_res.widen_factor, 3),
    }


def assess(agents, base_scenario, product,
           income_ref_map: Optional[Dict[str, float]],
           approved_drafts: List[Any], facts: List[Any],
           machine_numeric: Dict[str, float], point: float,
           store=None, geo: Optional[str] = None,
           product_ref: Optional[str] = None,
           decision_class: Optional[str] = None,
           today=None, alpha: float = 0.2) -> Dict[str, Any]:
    """Полная оценка неопределённости прогноза (Слой A + конформный Слой B)."""
    rel = reliability.weights(approved_drafts, facts, today=today)
    ens = _ensemble.run_ensemble(agents, approved_drafts, rel.weights, product,
                                 income_ref_map)
    spread = ens.spread if ens else 0.0
    budget = error_decomp.error_budget(agents, base_scenario, product,
                                       income_ref_map, spread)
    reg = _regime.detect_regime(machine_numeric)
    conf = None
    if store is not None and geo:
        conf = conformal.fit_from_store(store, geo, product_ref, alpha)
    interval = calibrated_interval(point, budget, reg, conf, decision_class,
                                   spread, alpha)
    return {
        "interval": interval,
        "ensemble": ens.to_dict() if ens else None,
        "ensemble_point": round(ens.point, 4) if ens else None,
        "error_budget": budget.to_dict(),
        "regime": reg.to_dict(),
        "reliability": rel.to_dict(),
        "conformal": conf.to_dict() if conf else None,
        "history_used": conf is not None,
    }
