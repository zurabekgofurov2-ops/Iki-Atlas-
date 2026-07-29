# -*- coding: utf-8 -*-
"""Локальная очередь «прогноз↔факт↔причина» (iki/telemetry_store.py) -- идемпотентная
сборка из уже существующего леджера прогноз↔факт (iki.decision.store), без сети."""

from __future__ import annotations

from iki.decision.model import ForecastRecord, OutcomeRecord
from iki.decision.store import DecisionStore
from iki.telemetry_store import TelemetryExportStore


def _seed_pair(store, pid_suffix, **fc_kw):
    base = dict(geo="UZ", product_ref="consumer_credit", family="credit",
               scenario_hash="sh-" + pid_suffix, decision_class="credit:probable:base",
               base_yes_rate=0.40, equilibrium_yes_rate=0.30, static_yes_rate=0.40,
               calib_version="c1", population_version="p1", seed=0, sample_size=100)
    base.update(fc_kw)
    fc = ForecastRecord(**base)
    pid = store.append_forecast(fc)
    store.append_outcome("UZ", OutcomeRecord(prediction_id=pid, actual_yes_rate=0.33,
                                             actual_n=500))
    return pid


def test_sync_from_decisions_builds_records_for_closed_pairs(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    _seed_pair(dstore, "a")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    added = export.sync_from_decisions(dstore, "UZ")
    assert added == 1
    pending = export.pending()
    assert len(pending) == 1
    assert pending[0]["outcome"]["actual_yes_rate"] == 0.33


def test_sync_is_idempotent_no_new_pairs_on_repeat(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    _seed_pair(dstore, "a")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    export.sync_from_decisions(dstore, "UZ")
    added_again = export.sync_from_decisions(dstore, "UZ")
    assert added_again == 0
    assert len(export.pending()) == 1


def test_sync_picks_up_only_new_pairs_incrementally(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    _seed_pair(dstore, "a")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    export.sync_from_decisions(dstore, "UZ")

    _seed_pair(dstore, "b")
    added = export.sync_from_decisions(dstore, "UZ")
    assert added == 1
    assert len(export.pending()) == 2


def test_pending_is_honestly_empty_when_nothing_queued(tmp_path):
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    assert export.pending() == []


def test_queue_survives_reload_from_disk(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    _seed_pair(dstore, "a")
    TelemetryExportStore(root=tmp_path / "telemetry").sync_from_decisions(dstore, "UZ")
    reloaded = TelemetryExportStore(root=tmp_path / "telemetry")
    assert len(reloaded.pending()) == 1
