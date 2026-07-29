# -*- coding: utf-8 -*-
"""Прогнозирование спроса/выручки (iki/forecast.py) — линейный тренд поверх
ИСТОРИИ леджера приёма интеграций, не одноразовый сценарий А1-А10. Каждый
проход синхронизации (ручной/автономный демон) добавляет период; честная
деградация при малом числе периодов/высоком разбросе."""

from __future__ import annotations

from iki.forecast import (
    _bucket_periods, forecast_field, forecast_fields, forecast_series, forecastable_fields,
)


def _rec(binding_id, pk, props, fetched_at):
    return {"binding_id": binding_id, "pk": pk, "props": props, "fetched_at": fetched_at}


def test_bucket_periods_groups_same_sync_pass_within_epsilon():
    """Строки одного прохода синхронизации приходят с fetched_at, отличающимся
    на доли секунды (часы вызываются на каждую строку, не на пакет) —
    должны схлопнуться в ОДИН период с суммой."""
    records = [
        _rec("b1", "r1", {"revenue": 100.0}, 1000.0),
        _rec("b1", "r2", {"revenue": 50.0}, 1000.2),
        _rec("b1", "r3", {"revenue": 30.0}, 1000.4),
    ]
    periods = _bucket_periods(records, "revenue")
    assert periods == [(1000.0, 180.0)]


def test_bucket_periods_separates_distinct_sync_passes():
    records = [
        _rec("b1", "r1", {"revenue": 100.0}, 1000.0),
        _rec("b1", "r1", {"revenue": 120.0}, 2000.0),   # следующий проход, тот же pk
        _rec("b1", "r1", {"revenue": 140.0}, 3000.0),
    ]
    periods = _bucket_periods(records, "revenue")
    assert [v for _, v in periods] == [100.0, 120.0, 140.0]


def test_bucket_periods_ignores_non_numeric_and_missing_field():
    records = [
        _rec("b1", "r1", {"revenue": "100"}, 1000.0),    # строка, не число -- исключаем
        _rec("b1", "r2", {"other": 5}, 1000.0),          # нет искомого поля
        _rec("b1", "r3", {"revenue": True}, 1000.0),     # bool -- НЕ число для наших целей
    ]
    assert _bucket_periods(records, "revenue") == []


def test_too_few_periods_honestly_refuses_forecast():
    periods = [(1000.0, 100.0), (2000.0, 110.0)]   # 2 точки -- прямая всегда "идеальна"
    r = forecast_series(periods)
    assert r["forecast"] == []
    assert r["confidence"] == "none"
    assert "недостаточно истории" in r["note"]


def test_growing_trend_detected_and_extrapolated():
    periods = [(float(i * 1000), 100.0 + i * 10.0) for i in range(12)]   # идеально линейный рост
    r = forecast_series(periods, horizon=3)
    assert r["trend"] == "растёт"
    assert len(r["forecast"]) == 3
    assert r["forecast"][0]["value"] > periods[-1][1]
    assert r["r2"] > 0.99                      # идеальная прямая -- почти идеальный R²
    assert r["confidence"] == "high"


def test_flat_series_detected_as_stable():
    periods = [(float(i * 1000), 100.0) for i in range(8)]
    r = forecast_series(periods)
    assert r["trend"] == "стабилен"
    assert abs(r["forecast"][0]["value"] - 100.0) < 1e-6


def test_declining_trend_detected():
    periods = [(float(i * 1000), 200.0 - i * 15.0) for i in range(8)]
    r = forecast_series(periods)
    assert r["trend"] == "падает"
    assert r["forecast"][0]["value"] < periods[-1][1]


def test_noisy_series_gets_low_confidence_not_hidden_uncertainty():
    """Разброс без чёткого тренда -- честно "low", не выдаём уверенный прогноз
    по шуму."""
    vals = [100.0, 140.0, 60.0, 130.0, 70.0, 150.0]
    periods = [(float(i * 1000), v) for i, v in enumerate(vals)]
    r = forecast_series(periods)
    assert r["confidence"] == "low"
    assert "мало истории/высокий разброс" in r["note"]


def test_forecast_bands_widen_around_point_estimate():
    periods = [(float(i * 1000), 100.0 + i * 5.0) for i in range(6)]
    r = forecast_series(periods)
    for pt in r["forecast"]:
        assert pt["low"] <= pt["value"] <= pt["high"]


def test_forecastable_fields_lists_only_numeric():
    class FakeStore:
        def ingest_log(self, binding_id=None):
            return [
                _rec("b1", "r1", {"revenue": 100.0, "region": "Ташкент"}, 1000.0),
                _rec("b1", "r2", {"units": 5}, 1000.0),
            ]
    fields = forecastable_fields(FakeStore())
    assert fields == ["revenue", "units"]


def test_forecast_field_end_to_end_via_store():
    class FakeStore:
        def ingest_log(self, binding_id=None):
            return [_rec("b1", "r1", {"revenue": 100.0 + i * 10}, float(i * 1000))
                   for i in range(5)]
    r = forecast_field(FakeStore(), "revenue")
    assert r["field"] == "revenue"
    assert r["confidence"] in ("low", "medium", "high")
    assert len(r["forecast"]) == 3   # дефолтный horizon


# --------------------------------------------------------------- сезонность
def test_too_few_periods_seasonality_is_honestly_absent():
    periods = [(1000.0, 100.0), (2000.0, 110.0)]
    r = forecast_series(periods)
    assert r["seasonality"]["detected"] is False
    assert r["seasonality"]["period"] is None


def test_pure_linear_trend_has_no_false_seasonality():
    """Идеально линейный ряд без всякого повторяющегося паттерна -- сезонность
    не должна находиться там, где её просто нет (иначе это переобучение на
    остатках, которые тут все ровно 0)."""
    periods = [(float(i * 1000), 100.0 + i * 10.0) for i in range(12)]
    r = forecast_series(periods)
    assert r["seasonality"]["detected"] is False


def test_seasonal_pattern_detected_and_adjusts_forecast():
    """Тренд + чёткий повторяющийся паттерн периода 4 (3 полных цикла) --
    сезонность обязана быть найдена, а прогноз -- скорректирован фазой,
    соответствующей позиции прогнозируемой точки в цикле."""
    pattern = [20.0, -20.0, 10.0, -10.0]
    periods = [(float(i * 1000), 100.0 + i * 5.0 + pattern[i % 4]) for i in range(12)]
    r = forecast_series(periods, horizon=4)
    assert r["seasonality"]["detected"] is True
    assert r["seasonality"]["period"] == 4
    assert r["seasonality"]["strength"] > 0.9   # паттерн точный, шума нет
    # прогноз на 4 периода вперёд обязан пройти ровно один полный цикл фаз ->
    # точки должны воспроизводить форму паттерна, а не быть плоской прямой
    values = [p["value"] for p in r["forecast"]]
    assert values[0] > values[1]        # фаза 0 (+20) выше фазы 1 (-20)
    assert values[2] > values[3]        # фаза 2 (+10) выше фазы 3 (-10)


def test_noisy_series_without_repeating_pattern_stays_undetected():
    vals = [100.0, 130.0, 115.0, 95.0, 140.0, 105.0, 90.0, 125.0]
    periods = [(float(i * 1000), v) for i, v in enumerate(vals)]
    r = forecast_series(periods)
    assert r["seasonality"]["detected"] is False


# --------------------------------------------------- совместный прогноз полей
def test_forecast_fields_defaults_to_all_available():
    class FakeStore:
        def ingest_log(self, binding_id=None):
            recs = []
            for i in range(6):
                recs.append(_rec("b1", f"r{i}", {"revenue": 100.0 + i * 10,
                                                  "units": 5.0 + i}, float(i * 1000)))
            return recs
    joint = forecast_fields(FakeStore())
    assert set(joint["fields"]) == {"revenue", "units"}
    assert set(joint["forecasts"].keys()) == {"revenue", "units"}
    assert joint["forecasts"]["revenue"]["field"] == "revenue"
    assert joint["forecasts"]["units"]["trend"] == "растёт"


def test_forecast_fields_filters_to_requested_subset():
    class FakeStore:
        def ingest_log(self, binding_id=None):
            recs = []
            for i in range(6):
                recs.append(_rec("b1", f"r{i}", {"revenue": 100.0 + i * 10,
                                                  "units": 5.0 + i,
                                                  "cost": 50.0}, float(i * 1000)))
            return recs
    joint = forecast_fields(FakeStore(), fields=["revenue", "not_a_real_field"])
    assert set(joint["forecasts"].keys()) == {"revenue"}   # неизвестное поле честно отфильтровано
    assert set(joint["fields"]) == {"revenue", "units", "cost"}   # но полный список полей не урезан
