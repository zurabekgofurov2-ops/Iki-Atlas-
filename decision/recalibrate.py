"""Офлайн-тренер калибровки на реальных исходах (Фаза 3, механизм B3).

Замыкает петлю: читает пары прогноз↔факт из леджера, оценивает систематическое
смещение прогноза и превращает его в EB-усаженную поправку базовой склонности
(``base_shift``→a0), детектирует дрейф режима и ПУБЛИКУЕТ новую иммутабельную
версию приоров. Инференс её не видит до следующего прогона (pinning) — обучение
строго отделено от инференса, детерминизм цел.

Систематический сдвиг — доминанта ошибки мисспецифицированных логит-моделей
(40–70%), поэтому снятие смещения через a0 даёт кратное падение ошибки. Усадка
(EB) не даёт переобучиться на редких рынках (3–5 наблюдений → крошечная
поправка). Тренер запускается CLI ``iki train`` вне контура инференса.
"""

from __future__ import annotations

import time
from typing import List, Optional, Tuple

from ..accuracy.empirical_bayes import fit_bias
from .drift import detect_drift
from .learned import LearnedPriors, LearnedStore
from .store import DecisionStore

#: перевод смещения доли «да» в поправку a0 (V-масштаб у порога решения)
_A0_PER_YESRATE = 2.0
#: жёсткий предел поправки a0 (защита от выброса)
_BASE_SHIFT_CLIP = 0.3
#: минимум закрытых исходов, чтобы вообще публиковать (иначе нейтраль)
_MIN_OUTCOMES = 3


def _pairs_residuals(store: DecisionStore, geo: str, product_ref: str
                     ) -> Tuple[List[float], int]:
    """Остатки (факт − прогноз) в хронологическом порядке наблюдения."""
    joined = store.load_pairs(geo, product_ref=product_ref)
    rows = []
    for fc, oc in joined:
        pred = (fc.equilibrium_yes_rate if fc.equilibrium_yes_rate is not None
                else fc.base_yes_rate)
        rows.append((oc.observed_at, float(oc.actual_yes_rate) - float(pred)))
    rows.sort(key=lambda r: r[0])         # по времени наблюдения (для дрейфа)
    return [r[1] for r in rows], len(rows)


def train(geo: str, product_ref: str, now: float = 0.0,
          decision_store: Optional[DecisionStore] = None,
          learned_store: Optional[LearnedStore] = None) -> LearnedPriors:
    """Обучить и опубликовать новую версию приоров по журналу прогноз↔факт.

    ``now`` — метка времени публикации (передаётся снаружи для детерминизма).
    При нехватке исходов возвращает нейтраль (нечему учиться).
    """
    dstore = decision_store or DecisionStore()
    lstore = learned_store or LearnedStore()

    residuals, n = _pairs_residuals(dstore, geo, product_ref)
    if n < _MIN_OUTCOMES:
        return LearnedPriors.neutral(geo, product_ref)

    # EB-усаженное смещение доли «да» → поправка a0 (снятие систематики)
    eb_bias, lam = fit_bias(residuals, prior_mean=0.0, tau2=0.02)
    base_shift = max(-_BASE_SHIFT_CLIP,
                     min(_BASE_SHIFT_CLIP, _A0_PER_YESRATE * eb_bias))

    drift = detect_drift(residuals)
    priors = LearnedPriors(
        geo=geo, product_ref=product_ref, base_shift=round(base_shift, 6),
        price_mult=1.0, risk_mult=1.0, confidence_temp=1.0,
        n_reconciled=n, lambda_used=round(lam, 4), drift=drift.to_dict(),
        created_at=now).with_version()
    lstore.publish(priors)
    return priors
