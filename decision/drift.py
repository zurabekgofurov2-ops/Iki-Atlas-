"""Детекция дрейфа рынка (Фаза 3, механизм B5).

Когда рынок меняет режим, старые приоры протухают. CUSUM ловит устойчивое
смещение ошибки прогноза за близкое к минимальному число наблюдений
(оптимальность Пейджа), EWMA — тренд. Сигнал дрейфа триггерит целевое
переобучение (тренер публикует новую версию под свежий режим).

Чистая детерминированная арифметика по временному ряду остатков (факт−прогноз),
отсортированному по времени наблюдения.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Sequence


@dataclass
class DriftVerdict:
    drift: bool
    cusum_max: float
    ewma_last: float
    n: int
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"drift": self.drift, "cusum_max": round(self.cusum_max, 4),
                "ewma_last": round(self.ewma_last, 4), "n": self.n,
                "note": self.note}


def detect_drift(residuals: Sequence[float], k: float = 0.02,
                 threshold: float = 0.15, ewma_alpha: float = 0.3,
                 ewma_threshold: float = 0.08) -> DriftVerdict:
    """Оценить дрейф по остаткам (факт − прогноз) в хронологическом порядке.

    :param k: «мёртвая зона» CUSUM (шум ниже неё не накапливается);
    :param threshold: порог CUSUM для сигнала дрейфа;
    :param ewma_alpha: сглаживание EWMA;
    :param ewma_threshold: порог |EWMA| для сигнала тренда.
    """
    r = list(residuals)
    n = len(r)
    if n == 0:
        return DriftVerdict(False, 0.0, 0.0, 0, "нет наблюдений")

    # CUSUM в обе стороны (систематическое смещение вверх/вниз)
    c_pos = c_neg = 0.0
    cusum_max = 0.0
    for x in r:
        c_pos = max(0.0, c_pos + x - k)
        c_neg = max(0.0, c_neg - x - k)
        cusum_max = max(cusum_max, c_pos, c_neg)

    # EWMA тренда
    ewma = r[0]
    for x in r[1:]:
        ewma = ewma_alpha * x + (1.0 - ewma_alpha) * ewma

    drift = cusum_max > threshold or abs(ewma) > ewma_threshold
    note = ("дрейф: устойчивое смещение ошибки — режим сменился"
            if drift else "режим стабилен")
    return DriftVerdict(drift=drift, cusum_max=cusum_max, ewma_last=ewma,
                        n=n, note=note)
