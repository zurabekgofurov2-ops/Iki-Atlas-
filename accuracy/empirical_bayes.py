"""Эмпирический Байес — усадка оценок к нейтрали (Фаза 3, механизм B3).

Рынок с 3 закрытыми исходами не должен переобучаться, с 50 — должен
откалиброваться. James–Stein/эмпирический Байес усаживает сырую оценку к
групповому среднему (нейтрали) тем сильнее, чем меньше наблюдений и чем больше
шум:

    θ̂ = λ·MLE + (1−λ)·μ,   λ = τ² / (τ² + σ²/n)

где τ² — априорная дисперсия сигнала, σ² — дисперсия шума наблюдения, n — число
наблюдений. Чистая арифметика, детерминирована.
"""

from __future__ import annotations

from typing import Sequence


def shrinkage_lambda(n: int, tau2: float, sigma2: float) -> float:
    """Коэффициент доверия сырой оценке λ ∈ [0,1] (метод моментов)."""
    if n <= 0 or tau2 <= 0:
        return 0.0
    return tau2 / (tau2 + sigma2 / n)


def shrink(estimate: float, prior_mean: float, n: int,
           tau2: float, sigma2: float) -> float:
    """EB-усаженная оценка: λ·estimate + (1−λ)·prior_mean."""
    lam = shrinkage_lambda(n, tau2, sigma2)
    return lam * estimate + (1.0 - lam) * prior_mean


def fit_bias(residuals: Sequence[float], prior_mean: float = 0.0,
             tau2: float = 0.02, floor_sigma2: float = 1e-4) -> "tuple[float, float]":
    """Оценить систематическое смещение по остаткам (факт − прогноз), EB-усаженное.

    Возвращает (усаженное_смещение, λ). σ² оценивается из самих остатков —
    шумные исходы → сильнее усадка; при одном наблюдении λ мал (не доверяем).
    """
    r = list(residuals)
    n = len(r)
    if n == 0:
        return prior_mean, 0.0
    mean = sum(r) / n
    if n >= 2:
        var = sum((x - mean) ** 2 for x in r) / (n - 1)
    else:
        var = 0.25            # одно наблюдение — максимальный шум, λ мал
    sigma2 = max(var, floor_sigma2)
    lam = shrinkage_lambda(n, tau2, sigma2)
    return lam * mean + (1.0 - lam) * prior_mean, lam
