# -*- coding: utf-8 -*-
"""Автономная синхронизация подключённых систем клиента — второй по-настоящему
автономный контур платформы (первый — :mod:`iki.events_daemon`, для мировых
новостей).

До этого модуля ``IntegrationHub.sync`` вызывался ТОЛЬКО по нажатию кнопки в
интерфейсе (``POST /api/sources/sync``) — то самое «легко забыть», о котором
предупреждал владелец продукта: если руководитель бизнеса не зайдёт и не
нажмёт «обновить», данные о собственном бизнесе в платформе устаревают молча.

Архитектура — прямое зеркало ``EventsDaemon`` (тот же цикл, та же дисциплина
изоляции сбоев), а не ``wde/scheduler.py`` (тот вообще ничего не запускает
сам — см. распоряжение проекта). Разница только в единице работы: там —
источник новостей, здесь — сохранённый :class:`iki.integrations.schema.IntegrationBinding`
(подключение клиента к его CRM/ERP/складу/аналитике).

Тестируемость: ``run_once()`` — чистая функция от инъецированных секретов/
транспортов (через ``IntegrationStore``/``SecretStore``), без сна и без
потока. ``start()``/``stop()`` — тонкая обёртка потоком поверх неё, для
рантайма (тот же контракт, что у ``EventsDaemon``)."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional

from .integrations import IntegrationBinding, IntegrationHub, directory
from .integrations.secrets import SecretStore
from .integrations.store import IntegrationStore
from .integrations.transports import build_transport

#: интервалы обновления по КАТЕГОРИИ платформы, секунд — та же идея, что
#: DEFAULT_INTERVALS в events_daemon.py: быстро меняющиеся источники (CRM,
#: продуктовая аналитика) — чаще, объёмные складские/учётные системы — реже
#: (полная выгрузка ERP/склада тяжелее и не меняется поминутно).
DEFAULT_INTERVALS: Dict[str, float] = {
    "crm": 2 * 3600.0,
    "analytics": 2 * 3600.0,
    "social": 4 * 3600.0,
    "saas": 4 * 3600.0,
    "spreadsheet": 6 * 3600.0,
    "storage": 6 * 3600.0,
    "erp": 12 * 3600.0,
    "warehouse": 12 * 3600.0,
    "webhook": 0.0,          # push-источник — опрашивать нечего, транспорта нет
    # -- расширение 2026-07-27: отрасли за пределами банка/розницы ----------
    "pos": 2 * 3600.0,           # касса — меняется в течение дня, как CRM
    "ecommerce": 2 * 3600.0,     # заказы маркетплейса — как CRM
    "industrial_iot": 1 * 3600.0,  # телеметрия завода — чаще всего остального
    "accounting": 12 * 3600.0,   # бухгалтерия — как ERP, не меняется поминутно
    "hr": 24 * 3600.0,           # кадры — меняются редко
    "core_banking": 12 * 3600.0,
    "logistics": 6 * 3600.0,
    "healthcare": 12 * 3600.0,
    "telecom": 6 * 3600.0,
    "insurance": 12 * 3600.0,
    "real_estate": 24 * 3600.0,
    "government": 24 * 3600.0,
    "public": 24 * 3600.0,
    "_default": 6 * 3600.0,
}


class IntegrationsDaemon:
    """Фоновая синхронизация всех включённых биндингов клиента -> леджер приёма.

    Один процесс, один экземпляр — как ``EventsDaemon``. Секрет каждого
    биндинга резолвится по хэндлу (``SecretStore``) только в момент прохода,
    нигде не хранится в памяти дольше одного вызова ``sync``."""

    def __init__(self, store: Optional[IntegrationStore] = None,
                 secrets: Optional[SecretStore] = None,
                 hub: Optional[IntegrationHub] = None,
                 intervals: Optional[Dict[str, float]] = None,
                 clock: Callable[[], float] = time.time,
                 on_report: Optional[Callable[[str, dict], None]] = None,
                 transport_kwargs: Optional[Dict[str, object]] = None,
                 industry_store: Any = None):
        self.store = store if store is not None else IntegrationStore()
        self.secrets = secrets if secrets is not None else SecretStore()
        self.hub = hub if hub is not None else IntegrationHub(store=self.store)
        self.intervals = dict(intervals) if intervals else dict(DEFAULT_INTERVALS)
        self._clock = clock
        self._last_synced: Dict[str, float] = {}
        self._on_report = on_report
        #: доп. параметры для build_transport (напр. fetch_fn/reader в тестах,
        #: чтобы не ходить в реальную сеть — тот же приём, что fetch_fn у
        #: EventsDaemon).
        self._transport_kwargs = dict(transport_kwargs or {})
        #: необязательный iki.industry_store.IndustryStore -- если передан,
        #: биндинги, помеченные target_object_type="industry_asset"/
        #: "industry_supplier", автоматически наполняют предиктивное
        #: обслуживание без ручного ввода формой (Фаза F: глубина внутренних
        #: данных). Инъектируется, не импортируется на уровне модуля -- этот
        #: демон не должен требовать industry_store.py без необходимости.
        self._industry_store = industry_store
        self._thread: Optional[threading.Thread] = None
        self._stop_flag = threading.Event()

    def _interval_for(self, category: str) -> float:
        return self.intervals.get(category, self.intervals["_default"])

    def _due_bindings(self) -> List[dict]:
        now = self._clock()
        due = []
        for rec in self.store.bindings():
            if not rec.get("enabled", True):
                continue
            try:
                platform = directory.get_platform(rec.get("platform_key", ""))
            except KeyError:
                continue                       # платформа исчезла из каталога -- пропускаем, не падаем
            interval = self._interval_for(platform.category)
            if interval <= 0:
                continue                       # push-источник (webhook) -- опрашивать нечего
            last = self._last_synced.get(rec["binding_id"])
            if last is None or (now - last) >= interval:
                due.append(rec)
        return due

    def run_once(self) -> List[dict]:
        """Один проход: синхронизировать все биндинги, чей интервал истёк.

        Возвращает список итогов (``{binding_id, ok, accepted, rejected,
        error}``) этого прохода. Сбой ОДНОГО подключения (недоступен API,
        неверный секрет, драйвер БД не установлен) не должен остановить
        синхронизацию остальных — та же дисциплина изоляции, что у
        ``EventsDaemon.run_once``."""
        now = self._clock()
        results: List[dict] = []
        for rec in self._due_bindings():
            bid = rec["binding_id"]
            self._last_synced[bid] = now       # помечаем "попытались" даже при сбое --
            outcome = self._sync_one(rec, now)  # иначе постоянно недоступный источник
            results.append(outcome)             # опрашивался бы на каждом проходе демона
            if self._on_report:
                self._on_report(bid, outcome)
        return results

    def _sync_one(self, rec: dict, now: float) -> dict:
        bid = rec["binding_id"]
        try:
            platform = directory.get_platform(rec.get("platform_key", ""))
            binding = IntegrationBinding.from_dict(rec)
            if not binding.field_map:
                outcome = {"binding_id": bid, "ok": False, "accepted": 0,
                          "rejected": 0, "error": "не заданы поля для импорта"}
            else:
                secret = self.secrets.get(rec.get("credentials_ref", "")) or ""
                transport = build_transport(platform.transport, secret=secret,
                                            endpoint=binding.endpoint,
                                            **self._transport_kwargs)
                if transport is None:
                    outcome = {"binding_id": bid, "ok": False, "accepted": 0,
                              "rejected": 0, "error": "push-источник, транспорта нет"}
                else:
                    report = self.hub.sync(binding, transport)
                    outcome = {"binding_id": bid, "ok": True,
                              "accepted": report.accepted, "rejected": report.rejected,
                              "error": ""}
                    if self._industry_store is not None and report.accepted:
                        try:
                            self._industry_store.sync_from_ingest(
                                [r.to_dict() for r in report.records], self.store)
                        except Exception:
                            pass   # риск-панель просто не обновится этим проходом, демон жив
        except Exception as e:                  # источник недоступен/секрет невалиден/
            outcome = {"binding_id": bid, "ok": False, "accepted": 0,  # драйвер не стоит --
                      "rejected": 0, "error": str(e)}                  # не роняем демон
        self.store.append_sync_log(
            bid, ok=outcome["ok"], accepted=outcome["accepted"],
            rejected=outcome["rejected"], error=outcome["error"], at=now)
        return outcome

    # -- управление потоком (рантайм; тесты используют run_once() напрямую) --
    def start(self, wake_interval: float = 300.0) -> None:
        if self._thread is not None:
            return
        self._stop_flag.clear()

        def loop():
            while not self._stop_flag.is_set():
                try:
                    self.run_once()
                except Exception:
                    pass   # один сбойный проход не должен убить демон навсегда
                self._stop_flag.wait(wake_interval)

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_flag.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None


__all__ = ["IntegrationsDaemon", "DEFAULT_INTERVALS"]
