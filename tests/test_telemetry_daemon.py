# -*- coding: utf-8 -*-
"""Пятый автономный контур платформы: TelemetryDaemon. run_once() -- чистая
функция (decision_store/export_store/clock инъецируются), start()/stop() --
тонкая обёртка потоком -- тот же контракт, что у остальных демонов."""

from __future__ import annotations

import time

from iki.decision.model import ForecastRecord, OutcomeRecord
from iki.decision.store import DecisionStore
from iki.telemetry_daemon import TelemetryDaemon
from iki.telemetry_store import TelemetryExportStore


def _seed_pair(store, geo, pid_suffix):
    fc = ForecastRecord(geo=geo, product_ref="consumer_credit", family="credit",
                        scenario_hash="sh-" + pid_suffix, decision_class="credit:probable:base",
                        base_yes_rate=0.40, equilibrium_yes_rate=0.30, static_yes_rate=0.40,
                        calib_version="c1", population_version="p1", seed=0, sample_size=100)
    pid = store.append_forecast(fc)
    store.append_outcome(geo, OutcomeRecord(prediction_id=pid, actual_yes_rate=0.33, actual_n=500))


def test_run_once_syncs_new_pairs_for_configured_geos(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    _seed_pair(dstore, "UZ", "a")
    _seed_pair(dstore, "KZ", "b")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    d = TelemetryDaemon(decision_store=dstore, export_store=export, geos=["UZ", "KZ"])
    total = d.run_once()
    assert total == 2
    assert len(export.pending()) == 2


def test_run_once_returns_zero_when_nothing_new(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    d = TelemetryDaemon(decision_store=dstore, export_store=export, geos=["UZ"])
    assert d.run_once() == 0


def test_run_once_only_geo_not_scanned_by_default_is_a_noop(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    _seed_pair(dstore, "KZ", "a")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    d = TelemetryDaemon(decision_store=dstore, export_store=export)   # default geos=["UZ"]
    assert d.run_once() == 0
    assert export.pending() == []


def test_one_geo_failing_does_not_stop_the_others(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    _seed_pair(dstore, "UZ", "a")
    _seed_pair(dstore, "KZ", "b")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    real_sync = export.sync_from_decisions

    def flaky(store, geo):
        if geo == "UZ":
            raise RuntimeError("boom")
        return real_sync(store, geo)
    export.sync_from_decisions = flaky

    d = TelemetryDaemon(decision_store=dstore, export_store=export, geos=["UZ", "KZ"])
    total = d.run_once()
    assert total == 1                      # KZ всё равно посчитался
    assert len(export.pending()) == 1


def test_on_synced_callback_fires_with_geo_and_count(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    _seed_pair(dstore, "UZ", "a")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    calls = []
    d = TelemetryDaemon(decision_store=dstore, export_store=export, geos=["UZ"],
                        on_synced=lambda geo, n: calls.append((geo, n)))
    d.run_once()
    assert calls == [("UZ", 1)]


def test_on_synced_not_called_when_nothing_new(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    calls = []
    d = TelemetryDaemon(decision_store=dstore, export_store=export, geos=["UZ"],
                        on_synced=lambda geo, n: calls.append((geo, n)))
    d.run_once()
    assert calls == []


def test_start_stop_thread_runs_and_terminates_cleanly(tmp_path):
    dstore = DecisionStore(root=tmp_path / "decisions")
    _seed_pair(dstore, "UZ", "a")
    export = TelemetryExportStore(root=tmp_path / "telemetry")
    d = TelemetryDaemon(decision_store=dstore, export_store=export, geos=["UZ"])
    d.start(wake_interval=0.05)
    time.sleep(0.3)
    d.stop(timeout=2.0)
    assert d._thread is None
    assert len(export.pending()) == 1   # реально собрало за время жизни потока
