"""Метрики качества вероятностного прогноза (Слой B, механизм 2).

Чистые детерминированные функции. Используются доказательным стендом
(:mod:`synthetic_truth`) и сводкой точности по журналу прогноз↔факт: Brier,
логарифмическая потеря, непрерывный ранжированный вероятностный счёт (CRPS для
нормального прогноза), кривая надёжности и ошибка калибровки (ECE).
"""

from __future__ import annotations

import math
from typing import Dict, List, Sequence, Tuple

import numpy as np

_EPS = 1e-9


def brier(preds: Sequence[float], actuals: Sequence[float]) -> float:
    """Средний квадрат ошибки вероятностного прогноза (0 — идеально)."""
    p = np.asarray(preds, dtype=float)
    a = np.asarray(actuals, dtype=float)
    if len(p) == 0:
        return 0.0
    return float(np.mean((p - a) ** 2))


def log_loss(preds: Sequence[float], actuals: Sequence[float]) -> float:
    """Логарифмическая потеря с клипом (устойчива к 0/1)."""
    p = np.clip(np.asarray(preds, dtype=float), _EPS, 1 - _EPS)
    a = np.asarray(actuals, dtype=float)
    if len(p) == 0:
        return 0.0
    return float(-np.mean(a * np.log(p) + (1 - a) * np.log(1 - p)))


def mape(preds: Sequence[float], actuals: Sequence[float]) -> float:
    """Средняя абсолютная процентная ошибка (по долям)."""
    p = np.asarray(preds, dtype=float)
    a = np.asarray(actuals, dtype=float)
    if len(p) == 0:
        return 0.0
    denom = np.where(np.abs(a) < _EPS, _EPS, np.abs(a))
    return float(np.mean(np.abs(p - a) / denom))


def crps_gaussian(mu: float, sigma: float, y: float) -> float:
    """CRPS для прогноза N(mu, sigma) и факта y (замкнутая форма Gneiting)."""
    sigma = max(sigma, _EPS)
    z = (y - mu) / sigma
    pdf = math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)
    cdf = 0.5 * (1 + math.erf(z / math.sqrt(2)))
    return float(sigma * (z * (2 * cdf - 1) + 2 * pdf - 1 / math.sqrt(math.pi)))


def coverage(lows: Sequence[float], highs: Sequence[float],
             actuals: Sequence[float]) -> float:
    """Доля фактов, попавших в предсказанный интервал (эмпирическое покрытие)."""
    lo = np.asarray(lows, dtype=float)
    hi = np.asarray(highs, dtype=float)
    a = np.asarray(actuals, dtype=float)
    if len(a) == 0:
        return 0.0
    return float(np.mean((a >= lo) & (a <= hi)))


def reliability_curve(preds: Sequence[float], actuals: Sequence[float],
                      bins: int = 10) -> Tuple[List[Dict[str, float]], float]:
    """Кривая надёжности и ошибка калибровки (ECE).

    Возвращает список бинов (средний прогноз vs фактическая частота) и ECE —
    средневзвешенное расхождение. ECE→0 означает, что «78%» действительно
    сбывается в 78% случаев.
    """
    p = np.asarray(preds, dtype=float)
    a = np.asarray(actuals, dtype=float)
    n = len(p)
    if n == 0:
        return [], 0.0
    edges = np.linspace(0.0, 1.0, bins + 1)
    curve: List[Dict[str, float]] = []
    ece = 0.0
    for b in range(bins):
        lo, hi = edges[b], edges[b + 1]
        mask = (p >= lo) & (p < hi) if b < bins - 1 else (p >= lo) & (p <= hi)
        cnt = int(mask.sum())
        if cnt == 0:
            continue
        conf = float(p[mask].mean())
        freq = float(a[mask].mean())
        curve.append({"bin": round((lo + hi) / 2, 3), "confidence": round(conf, 4),
                      "frequency": round(freq, 4), "n": cnt})
        ece += (cnt / n) * abs(conf - freq)
    return curve, float(ece)
