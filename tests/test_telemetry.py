# -*- coding: utf-8 -*-
"""«Прогноз↔факт↔причина» (iki/telemetry.py) — обучающая запись собирается ТОЛЬКО
из ForecastRecord/OutcomeRecord, поэтому decision_text (где реально может быть
специфика клиента) структурно недостижим -- это не фильтр, который можно
забыть, а свойство того, из каких данных строится запись."""

from __future__ import annotations

from iki.decision.model import ForecastRecord, OutcomeRecord
from iki.telemetry import build_training_record


def _fc(**kw):
    base = dict(geo="UZ", product_ref="consumer_credit", family="credit",
               scenario_hash="sh1", decision_class="credit:probable:base",
               base_yes_rate=0.40, equilibrium_yes_rate=0.30, static_yes_rate=0.40,
               calib_version="c1", population_version="p1", seed=0, sample_size=100)
    base.update(kw)
    return ForecastRecord(**base)


def _oc(pid, **kw):
    base = dict(prediction_id=pid, actual_yes_rate=0.33, actual_n=500)
    base.update(kw)
    return OutcomeRecord(**base)


def test_record_carries_structural_forecast_and_outcome_fields():
    fc = _fc()
    oc = _oc(fc.prediction_id)
    rec = build_training_record(fc, oc)
    assert rec["prediction_id"] == fc.prediction_id
    assert rec["product_ref"] == "consumer_credit"
    assert rec["forecast"]["equilibrium_yes_rate"] == 0.30
    assert rec["outcome"]["actual_yes_rate"] == 0.33
    assert rec["outcome"]["actual_n"] == 500


def test_record_cannot_carry_decision_text_structurally():
    """ForecastRecord/OutcomeRecord не имеют поля decision_text вовсе -- строим
    запись только из них, поэтому свободный текст решения физически не может
    попасть в обучающую запись через этот путь."""
    fc = _fc()
    oc = _oc(fc.prediction_id)
    rec = build_training_record(fc, oc)
    blob = str(rec)
    assert "decision_text" not in blob
    assert not hasattr(fc, "decision_text")
    assert not hasattr(oc, "decision_text")


def test_cause_is_honestly_empty_when_causal_layer_was_off():
    fc = _fc()   # root_vector/model_channels/... не заданы -> пустые по умолчанию
    oc = _oc(fc.prediction_id)
    rec = build_training_record(fc, oc)
    assert rec["cause"] == {}
    assert rec["has_causal_explanation"] is False


def test_cause_present_when_causal_layer_was_on():
    fc = _fc(root_vector={"central_bank.policy_rate": 0.2},
            model_channels={"base": 0.1, "afford": -0.05},
            scenario_levers={"price_change": 0.05})
    oc = _oc(fc.prediction_id)
    rec = build_training_record(fc, oc)
    assert rec["cause"]["root_vector"] == {"central_bank.policy_rate": 0.2}
    assert rec["cause"]["model_channels"] == {"base": 0.1, "afford": -0.05}
    assert rec["cause"]["scenario_levers"] == {"price_change": 0.05}
    assert "calibrated_coeffs" not in rec["cause"]     # честно не заявляем то, чего не было
    assert rec["has_causal_explanation"] is True


def test_cause_partial_when_only_some_causal_fields_populated():
    fc = _fc(root_vector={"market.competitor_rate_rel": 0.1})
    oc = _oc(fc.prediction_id)
    rec = build_training_record(fc, oc)
    assert set(rec["cause"].keys()) == {"root_vector"}
    assert rec["has_causal_explanation"] is True
