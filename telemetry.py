# -*- coding: utf-8 -*-
"""«Прогноз ↔ факт ↔ причина» — обучающая запись для будущего централизованного
самообучения по флоту клиентов (пятый автономный контур, см. ``config.telemetry_default``).

Не просто пара прогноз/факт — а ТРОЙКА: прогноз, реальный исход, и ПРИЧИНА
(причинная декомпозиция — какие механизмы/каналы графа были задействованы и
с каким весом). Без причины система училась бы только "прогноз разошёлся с
фактом на X%", но не "почему" — а именно "почему" даёт возможность уточнять
ЛОГИКУ рынка (какие причинные связи подтверждаются реальностью, какие нет),
а не просто дрейфовать точку прогноза.

Собирается из уже существующего локального леджера (``iki.decision.store``,
``ForecastRecord``/``OutcomeRecord``) — эти пары платформа и так копит для
собственной калибровки (см. модульный докстринг ``decision/model.py``); этот
модуль лишь строит из них АНОНИМИЗИРОВАННУЮ, готовую к передаче запись.

Честная граница по анонимности: ``decision_text`` (свободный текст решения,
где реально может быть специфика клиента — "поднять ставку для нашего
крупнейшего клиента") — это поле ``Decision``, НЕ ``ForecastRecord``/
``OutcomeRecord``. Строя запись только из этих двух источников, мы СТРУКТУРНО
не можем случайно утащить свободный текст решения — не потому что где-то
стоит фильтр, который можно забыть, а потому что этого поля здесь просто нет
в данных, из которых собирается запись.

Причинная часть (``cause``) честно пустая, если ``IKI_CAUSAL`` был выключен
на момент прогноза (``ForecastRecord.root_vector`` и соседние поля тогда сами
пусты, см. ``ForecastRecord.to_dict()``) — не выдумываем причину, которой
не было.
"""

from __future__ import annotations

from typing import Any, Dict

from .decision.model import ForecastRecord, OutcomeRecord


def build_training_record(fc: ForecastRecord, oc: OutcomeRecord) -> Dict[str, Any]:
    """Построить анонимизированную запись «прогноз↔факт↔причина» из одной
    сматченной пары леджера (см. ``DecisionStore.load_pairs``)."""
    cause: Dict[str, Any] = {}
    if fc.root_vector:
        cause["root_vector"] = dict(fc.root_vector)
    if fc.model_channels:
        cause["model_channels"] = dict(fc.model_channels)
    if fc.scenario_levers:
        cause["scenario_levers"] = dict(fc.scenario_levers)
    if fc.calibrated_coeffs:
        cause["calibrated_coeffs"] = dict(fc.calibrated_coeffs)

    return {
        "prediction_id": fc.prediction_id,
        "product_ref": fc.product_ref,
        "family": fc.family,
        "decision_class": fc.decision_class,
        "geo": fc.geo,
        "forecast": {
            "base_yes_rate": fc.base_yes_rate,
            "equilibrium_yes_rate": fc.equilibrium_yes_rate,
            "static_yes_rate": fc.static_yes_rate,
            "interval_low": fc.interval_low,
            "interval_high": fc.interval_high,
            "avg_confidence": fc.avg_confidence,
            "regime_shifted": fc.regime_shifted,
            "sample_scope": fc.sample_scope,
        },
        "outcome": {
            "actual_yes_rate": oc.actual_yes_rate,
            "error": oc.error,
            "abs_pct_error": oc.abs_pct_error,
            "in_interval": oc.in_interval,
            "actual_n": oc.actual_n,
        },
        "cause": cause,
        "has_causal_explanation": bool(cause),
        "calib_version": fc.calib_version,
        "population_version": fc.population_version,
        "prior_version": fc.prior_version,
        "created_at": fc.created_at,
        "observed_at": oc.observed_at,
    }


__all__ = ["build_training_record"]
