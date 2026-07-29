# -*- coding: utf-8 -*-
"""Второй по-настоящему автономный контур платформы: фоновая синхронизация
подключённых систем клиента (iki/integrations_daemon.py). run_once() -- чистая
функция (clock/секреты/транспорт инъецируются), start()/stop() -- тонкая
обёртка потоком, проверяется отдельно и коротко -- то же деление, что у
test_events_daemon.py."""

from __future__ import annotations

import json
import time

import pytest

from iki.integrations.schema import ConsentScope, FieldMapping, IntegrationBinding
from iki.integrations.store import IntegrationStore
from iki.integrations.secrets import SecretStore
from iki.integrations.runtime import IntegrationHub
from iki.integrations_daemon import IntegrationsDaemon


def _fixed_clock(box):
    return lambda: box[0]


def _binding(client_id="c1", platform_key="custom_rest", endpoint="https://api.example/rows",
            enabled=True, with_field_map=True):
    consent = ConsentScope(client_id=client_id, purpose="test", lawful_basis="contract",
                          granted=True)
    fmap = [FieldMapping(source_field="revenue", target_prop="revenue", category="finance")] \
        if with_field_map else []
    return IntegrationBinding(client_id=client_id, platform_key=platform_key,
                              credentials_ref="", consent=consent, field_map=fmap,
                              endpoint=endpoint, enabled=enabled)


def _daemon(tmp_path, fetch_fn=None, **kw):
    store = IntegrationStore(root=tmp_path / "integrations")
    secrets = SecretStore(root=tmp_path / "integrations")
    hub = IntegrationHub(store=store)
    tkw = {"fetch_fn": fetch_fn} if fetch_fn is not None else {}
    return IntegrationsDaemon(store=store, secrets=secrets, hub=hub,
                              transport_kwargs=tkw, **kw), store, secrets


def test_run_once_syncs_due_binding_and_stores_ingest(tmp_path):
    d, store, _ = _daemon(tmp_path, fetch_fn=lambda url: json.dumps([{"revenue": 100}]))
    store.put_binding(_binding())
    results = d.run_once()
    assert len(results) == 1
    assert results[0]["ok"] is True
    assert results[0]["accepted"] == 1
    assert len(store.ingest_log()) == 1


def test_run_once_skips_binding_not_yet_due(tmp_path):
    box = [1000.0]
    calls = []
    def fetch(url):
        calls.append(url)
        return json.dumps([{"revenue": 1}])
    d, store, _ = _daemon(tmp_path, fetch_fn=fetch, clock=_fixed_clock(box),
                         intervals={"saas": 3600.0, "_default": 3600.0})
    store.put_binding(_binding())
    d.run_once()
    assert len(calls) == 1
    box[0] += 10.0
    d.run_once()
    assert len(calls) == 1   # интервал (1ч) ещё не истёк


def test_run_once_resyncs_after_interval_elapses(tmp_path):
    box = [1000.0]
    calls = []
    def fetch(url):
        calls.append(url)
        return json.dumps([{"revenue": 1}])
    d, store, _ = _daemon(tmp_path, fetch_fn=fetch, clock=_fixed_clock(box),
                         intervals={"saas": 100.0, "_default": 100.0})
    store.put_binding(_binding())
    d.run_once()
    box[0] += 200.0
    d.run_once()
    assert len(calls) == 2


def test_one_binding_failing_does_not_stop_others(tmp_path):
    def fetch(url):
        if "bad" in url:
            raise TimeoutError("недоступен")
        return json.dumps([{"revenue": 1}])
    d, store, _ = _daemon(tmp_path, fetch_fn=fetch)
    store.put_binding(_binding(client_id="c1", endpoint="https://bad.example/rows"))
    store.put_binding(_binding(client_id="c2", endpoint="https://ok.example/rows"))
    results = d.run_once()
    assert len(results) == 2
    by_ok = {r["ok"] for r in results}
    assert by_ok == {True, False}
    failed = [r for r in results if not r["ok"]]
    assert "недоступен" in failed[0]["error"]


def test_disabled_binding_is_skipped(tmp_path):
    calls = []
    d, store, _ = _daemon(tmp_path, fetch_fn=lambda url: (calls.append(url), "[]")[1])
    store.put_binding(_binding(enabled=False))
    results = d.run_once()
    assert results == []
    assert calls == []


def test_binding_without_field_map_is_skipped_honestly(tmp_path):
    d, store, _ = _daemon(tmp_path, fetch_fn=lambda url: json.dumps([{"revenue": 1}]))
    store.put_binding(_binding(with_field_map=False))
    results = d.run_once()
    assert len(results) == 1
    assert results[0]["ok"] is False
    assert "поля" in results[0]["error"]


def test_webhook_platform_is_never_polled(tmp_path):
    calls = []
    d, store, _ = _daemon(tmp_path, fetch_fn=lambda url: (calls.append(url), "[]")[1])
    store.put_binding(_binding(platform_key="custom_webhook", endpoint=""))
    results = d.run_once()
    assert results == []
    assert calls == []


def test_unknown_platform_key_is_skipped_not_raised(tmp_path):
    d, store, _ = _daemon(tmp_path, fetch_fn=lambda url: "[]")
    store.put_binding(_binding(platform_key="does_not_exist"))
    results = d.run_once()
    assert results == []


def test_sync_log_records_outcome(tmp_path):
    d, store, _ = _daemon(tmp_path, fetch_fn=lambda url: json.dumps([{"revenue": 5}]))
    b = _binding()
    store.put_binding(b)
    d.run_once()
    last = store.last_sync(b.binding_id)
    assert last is not None
    assert last["ok"] is True
    assert last["accepted"] == 1


def test_on_report_callback_fires_per_binding(tmp_path):
    seen = []
    d, store, _ = _daemon(tmp_path, fetch_fn=lambda url: json.dumps([{"revenue": 1}]),
                         on_report=lambda bid, outcome: seen.append((bid, outcome["ok"])))
    b = _binding()
    store.put_binding(b)
    d.run_once()
    assert seen == [(b.binding_id, True)]


def test_start_stop_thread_runs_and_terminates_cleanly(tmp_path):
    d, store, _ = _daemon(tmp_path, fetch_fn=lambda url: json.dumps([{"revenue": 1}]),
                         intervals={"_default": 0.01})
    store.put_binding(_binding())
    d.start(wake_interval=0.05)
    time.sleep(0.3)
    d.stop(timeout=2.0)
    assert len(store.ingest_log()) >= 1
    assert d._thread is None


# -------------------------------------- глубина внутренних данных (Фаза F)
def test_successful_sync_populates_industry_store_when_tagged(tmp_path):
    """Биндинг, помеченный target_object_type="industry_asset", должен сам,
    автономно, наполнить риск-панель предиктивного обслуживания -- без
    ручного ввода формой."""
    from iki.industry_store import IndustryStore
    industry = IndustryStore(root=tmp_path / "industry")
    consent = ConsentScope(client_id="c1", purpose="test", lawful_basis="contract", granted=True)
    fmap = [FieldMapping(source_field="asset_id", target_prop="asset_id"),
           FieldMapping(source_field="temp", target_prop="temp")]
    b = IntegrationBinding(client_id="c1", platform_key="custom_rest", credentials_ref="",
                          consent=consent, field_map=fmap, endpoint="https://api.example/assets",
                          target_object_type="industry_asset")
    d, store, _ = _daemon(tmp_path,
                         fetch_fn=lambda url: json.dumps([{"asset_id": "gin-01", "temp": 91.5}]),
                         industry_store=industry)
    store.put_binding(b)
    d.run_once()
    assets = industry.all_assets()
    assert len(assets) == 1 and assets[0].asset_id == "gin-01" and assets[0].temp == 91.5


def test_no_industry_store_injected_is_a_noop(tmp_path):
    """industry_store не передан (по умолчанию None) -- поведение прежнее,
    просто ничего не наполняется, демон не падает."""
    consent = ConsentScope(client_id="c1", purpose="test", lawful_basis="contract", granted=True)
    fmap = [FieldMapping(source_field="asset_id", target_prop="asset_id")]
    b = IntegrationBinding(client_id="c1", platform_key="custom_rest", credentials_ref="",
                          consent=consent, field_map=fmap, endpoint="https://api.example/assets",
                          target_object_type="industry_asset")
    d, store, _ = _daemon(tmp_path, fetch_fn=lambda url: json.dumps([{"asset_id": "gin-01"}]))
    store.put_binding(b)
    results = d.run_once()
    assert results[0]["ok"] is True   # синхронизация сама прошла успешно
