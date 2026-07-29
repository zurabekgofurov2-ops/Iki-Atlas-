# -*- coding: utf-8 -*-
"""Предиктивное обслуживание (iki/industry/predict.py): калибровка порогов по
типу актива + защита от физически неправдоподобных значений телеметрии.

Найдено вживую (Фаза F): CSV с выручкой по региону по ошибке смаплен в поле
"temp" биндинга industry_asset -- без проверки правдоподобности платформа
молча выдавала failure_risk=1.0 ("актив горит") по значению 800000, хотя это
вообще не температура. Второй найденный недостаток: один жёстко зашитый порог
температуры/вибрации применялся ко ВСЕМ типам активов -- котёл (150-250°C) и
чиллер (5-25°C) физически не могут делить один норматив с обычной машиной.
"""

from __future__ import annotations

from iki.industry.model import Asset, Supplier
from iki.industry.predict import asset_drift, failure_risk, resilience, supplier_drift


def test_machine_profile_unchanged_from_original_thresholds():
    """Регресс: профиль "machine" (дефолт) -- те же пороги, что были ЕДИНСТВЕННЫМИ
    до калибровки по типу, чтобы существующие клиенты/тесты не увидели скачка."""
    a = Asset(asset_id="gin-01", asset_type="machine", temp=96.0, vibration=9.0, hours=39000)
    r = failure_risk(a)
    assert r["failure_risk"] > 0.9
    assert r["confidence"] == "high"
    assert r["warnings"] == []


def test_boiler_profile_uses_higher_temperature_threshold():
    """150°C -- нормальная рабочая температура котла, не авария; тот же градус
    на профиле "machine" был бы far за критикой."""
    boiler_normal = Asset(asset_id="b1", asset_type="boiler", temp=180.0, vibration=1.5)
    machine_same_temp = Asset(asset_id="m1", asset_type="machine", temp=180.0, vibration=1.5)
    r_boiler = failure_risk(boiler_normal)
    r_machine = failure_risk(machine_same_temp)
    assert r_boiler["factors"]["temp"] < 0.5          # для котла это в пределах нормы
    assert r_machine["factors"]["temp"] == 1.0        # для обычной машины -- давно критично


def test_chiller_profile_uses_lower_temperature_threshold():
    """8°C -- нормальная рабочая температура чиллера (профиль ok=5°C), но она же
    была бы риском=0 и на профиле "machine" по чистой случайности -- проверяем
    показательный контраст: 15°C уже треть пути к критике чиллера (25°C), но
    для "machine" (crit=95°C) до критики там ещё далеко."""
    a_chiller = Asset(asset_id="c1", asset_type="chiller", temp=15.0)
    a_machine = Asset(asset_id="m1", asset_type="machine", temp=15.0)
    r_chiller = failure_risk(a_chiller)
    r_machine = failure_risk(a_machine)
    assert r_chiller["factors"]["temp"] > r_machine["factors"]["temp"]
    assert r_machine["factors"]["temp"] == 0.0        # 15°C -- ниже "ok" обычной машины


def test_unknown_asset_type_falls_back_to_machine_with_warning():
    a = Asset(asset_id="x1", asset_type="conveyor_belt_v2", temp=96.0, vibration=9.0)
    r = failure_risk(a)
    assert r["failure_risk"] > 0.9                    # тот же расчёт, что machine
    assert any("не в профиле калибровки" in w for w in r["warnings"])


def test_implausible_temp_value_is_excluded_not_treated_as_critical():
    """Живой баг: revenue (800000) по ошибке маппинга попал в поле temp. Должно
    быть честно исключено из расчёта риска и предупреждено -- НЕ failure_risk=1.0."""
    a = Asset(asset_id="tashkent", asset_type="machine", temp=800000.0)
    r = failure_risk(a)
    assert "temp" not in r["factors"]
    assert r["failure_risk"] == 0.0
    assert r["confidence"] == "low"                  # признак исключён -- покрытие ниже
    assert any("temp=800000" in w and "вне правдоподобного диапазона" in w
              for w in r["warnings"])


def test_implausible_vibration_and_error_rate_also_guarded():
    a = Asset(asset_id="a2", asset_type="machine", vibration=-5.0, error_rate=500.0)
    r = failure_risk(a)
    assert "vibration" not in r["factors"]
    assert "error_rate" not in r["factors"]
    assert len(r["warnings"]) == 2


def test_plausible_but_critical_value_still_flags_real_risk():
    """Защита от мусора не должна прятать РЕАЛЬНУЮ аварию: 130°C у обычной
    машины физически правдоподобно (внутри диапазона) и по-прежнему критично."""
    a = Asset(asset_id="a3", asset_type="machine", temp=130.0)
    r = failure_risk(a)
    assert "temp" in r["factors"] and r["factors"]["temp"] == 1.0
    assert r["failure_risk"] > 0.0
    assert r["warnings"] == []


def test_no_sensors_at_all_is_still_honest():
    a = Asset(asset_id="a4", asset_type="pump")
    r = failure_risk(a)
    assert r["failure_risk"] == 0.0
    assert r["confidence"] == "low"
    assert r["warnings"] == []           # нет данных -- не "мусор", просто пусто


# --------------------------------------------------- тренд по истории (asset_drift)
def _snap(temp):
    return Asset(asset_id="gin-01", asset_type="machine", temp=temp)


def test_asset_drift_honestly_undetermined_with_too_little_history():
    hist = [_snap(70.0), _snap(72.0), _snap(74.0)]   # 3 снимка -- меньше минимума
    d = asset_drift(hist)
    assert d["drift"] is None
    assert d["drifting"] is False
    assert "мало истории" in d["note"]


def test_asset_drift_empty_history_is_honest_not_a_crash():
    d = asset_drift([])
    assert d["asset_id"] is None
    assert d["drifting"] is False


def test_asset_drift_catches_worsening_trend_before_threshold_breach():
    """Ключевой сценарий задачи: последний снимок сам по себе ЕЩЁ не высокий
    риск (failure_risk < 0.6 -- порог из resilience()), но тренд база->текущее
    уже явно ползёт к критике -- asset_drift обязан поймать это РАНЬШЕ, чем
    failure_risk среагирует на разовый снимок."""
    hist = [_snap(60.0), _snap(61.0), _snap(62.0),    # база: mean=61, у нормы
            _snap(70.0), _snap(72.0), _snap(74.0)]     # текущее: mean=72, ползёт к 95
    last_risk = failure_risk(hist[-1])
    assert last_risk["failure_risk"] < 0.6            # ещё не "высокий риск"

    d = asset_drift(hist)
    assert d["drifting"] is True
    assert d["drift"] > 0.2
    assert "signals" in d and "temp_change" in d["signals"]
    assert "УХУДШАЮТСЯ" in d["note"]


def test_asset_drift_stable_readings_are_not_flagged():
    hist = [_snap(70.0), _snap(71.0), _snap(69.0), _snap(70.5), _snap(70.0), _snap(69.5)]
    d = asset_drift(hist)
    assert d["drifting"] is False
    assert "в пределах базлайна" in d["note"]


def test_asset_drift_ignores_implausible_readings_in_history():
    """Тот же принцип защиты от мусора, что у failure_risk (revenue,
    смапленный в temp) -- физически неправдоподобное значение в ОДНОМ снимке
    истории не должно портить расчёт тренда по остальным."""
    hist = [_snap(60.0), _snap(61.0), _snap(62.0),
            _snap(800000.0),                          # мусор -- один из снимков
            _snap(72.0), _snap(74.0)]
    d = asset_drift(hist)
    assert d["drifting"] is True                       # тренд по остальным честным снимкам виден
    assert d["drift"] < 1.0


def test_asset_drift_falls_back_to_machine_profile_for_unknown_type():
    hist = [Asset(asset_id="x1", asset_type="conveyor_v2", temp=t)
           for t in (60.0, 61.0, 62.0, 70.0, 72.0, 74.0)]
    d = asset_drift(hist)
    assert d["drifting"] is True                        # тот же расчёт, что и профиль "machine"


# --------------------------------------------------- resilience() с историей
def test_resilience_backward_compatible_without_histories():
    a = Asset(asset_id="a1", asset_type="machine", temp=50.0)
    s = Supplier(supplier_id="s1", lead_times=[5, 5, 5, 5], defect_rates=[0.01] * 4)
    r = resilience([a], [s])
    assert r["assets_worsening"] == []                  # ключ есть, но пуст без истории


def test_resilience_surfaces_worsening_asset_not_yet_high_risk():
    worsening_hist = [_snap(60.0), _snap(61.0), _snap(62.0), _snap(70.0), _snap(72.0), _snap(74.0)]
    a = worsening_hist[-1]
    r = resilience([a], [], asset_histories={"gin-01": worsening_hist})
    assert "gin-01" in r["assets_worsening"]
    assert "gin-01" not in r["assets_high_risk"]         # ещё не высокий риск по порогу
    assert r["resilience_score"] < 1.0


def test_resilience_does_not_double_count_already_high_risk_asset():
    high_risk_hist = [_snap(90.0), _snap(91.0), _snap(92.0), _snap(96.0), _snap(97.0), _snap(98.0)]
    a = high_risk_hist[-1]
    r = resilience([a], [], asset_histories={"gin-01": high_risk_hist})
    assert "gin-01" in r["assets_high_risk"]
    assert "gin-01" not in r["assets_worsening"]         # уже учтён в high_risk -- не дублируем


def test_resilience_stable_assets_are_not_worsening():
    stable_hist = [_snap(70.0), _snap(71.0), _snap(69.0), _snap(70.0), _snap(70.5), _snap(69.5)]
    a = stable_hist[-1]
    r = resilience([a], [], asset_histories={"gin-01": stable_hist})
    assert r["assets_worsening"] == []
    assert r["resilience_score"] == 1.0
