"""Байт-заморозка ForecastRecord (Фаза 5): при выключенном причинном слое
строка леджера байт-в-байт совпадает с прежней — новые причинные ключи не
попадают в выхлоп, пока пусты (обратная совместимость).
"""

import json

from iki.decision.model import ForecastRecord

#: набор ключей ForecastRecord.to_dict() ДО причинного слоя (контракт леджера).
#: interval_low/interval_high добавлены осознанно (баг «coverage всегда 0» —
#: без границ интервала accuracy_summary не могла честно посчитать покрытие);
#: это единственное намеренное расширение схемы, причинные ключи по-прежнему
#: отсутствуют при выключенном IKI_CAUSAL.
_LEGACY_FORECAST_KEYS = {
    "geo", "product_ref", "family", "scenario_hash", "decision_class",
    "base_yes_rate", "equilibrium_yes_rate", "static_yes_rate",
    "interval_low", "interval_high", "sample_scope",
    "peak_demand", "avg_confidence", "ensemble_spread", "sigma2_scenario",
    "sigma2_param", "sigma2_pop", "regime_shifted", "top_sources",
    "low_provenance", "prices_star", "sentiment_star", "trust_star",
    "converged_at", "v_bar", "calib_version", "population_version",
    "prior_version", "seed", "sample_size", "created_at", "prediction_id",
}


def _fr(**kw):
    base = dict(geo="UZ", product_ref="consumer_credit", family="credit",
                scenario_hash="sh", decision_class="credit:probable:base",
                base_yes_rate=0.4, equilibrium_yes_rate=0.3, static_yes_rate=0.4,
                seed=0, sample_size=1000, created_at=1000.0)
    base.update(kw)
    return ForecastRecord(**base)


def test_forecast_keys_frozen_when_causal_off():
    """Без причинных полей — ровно прежний набор ключей (никаких root_vector и пр.)."""
    d = _fr().to_dict()
    assert set(d.keys()) == _LEGACY_FORECAST_KEYS
    for k in ("root_vector", "model_channels", "scenario_levers", "calibrated_coeffs"):
        assert k not in d


def test_forecast_bytes_stable_off():
    """Сериализованная строка детерминирована и не содержит причинных ключей."""
    line = json.dumps(_fr().to_dict(), ensure_ascii=False, separators=(",", ":"))
    assert "root_vector" not in line
    assert json.dumps(_fr().to_dict(), ensure_ascii=False, separators=(",", ":")) == line


def test_forecast_surfaces_causal_when_set():
    """С заполненным рут-вектором причинные ключи появляются в выхлопе."""
    d = _fr(root_vector={"central_bank.inflation_rate": 0.09},
            model_channels={"price": -0.1}).to_dict()
    assert d["root_vector"] == {"central_bank.inflation_rate": 0.09}
    assert d["model_channels"] == {"price": -0.1}
    # пустые из остальных причинных ключей всё ещё скрыты
    assert "scenario_levers" not in d and "calibrated_coeffs" not in d


def test_forecast_roundtrip_with_causal():
    fr = _fr(root_vector={"central_bank.inflation_rate": 0.09})
    restored = ForecastRecord.from_dict(fr.to_dict())
    assert restored.root_vector == {"central_bank.inflation_rate": 0.09}
    assert restored.prediction_id == fr.prediction_id   # id не зависит от рут-полей
