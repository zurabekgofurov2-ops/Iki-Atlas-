# -*- coding: utf-8 -*-
"""Автономная сборка обучающего сигнала «прогноз↔факт↔причина» — пятый
автономный контур платформы (первый — мировые новости, второй — интеграции
клиента, третий — конкурентная разведка, четвёртый — алерты/черновики; см.
iki/events_daemon.py, iki/integrations_daemon.py, iki/competitors_daemon.py,
iki/alerts_daemon.py).

Периодически подбирает НОВЫЕ закрытые пары прогноз↔факт (леджер, который
платформа и так копит для собственной калибровки, см. iki.decision.store) и
кладёт анонимизированные обучающие записи в локальную очередь
(iki.telemetry_store.TelemetryExportStore) — без сети, без свободного текста
решения (см. iki.telemetry — структурная граница, не фильтр).

Тот же контракт тестируемости, что у остальных демонов: run_once() — чистая
функция без сна и потока; start()/stop() — тонкая обёртка потоком."""

from __future__ import annotations

import threading
import time
from typing import Callable, List, Optional

from .decision.store import DecisionStore
from .telemetry_store import TelemetryExportStore


class TelemetryDaemon:
    """Фоновая сборка очереди обучающих записей по всем известным географиям."""

    def __init__(self, *, decision_store: Optional[DecisionStore] = None,
                 export_store: Optional[TelemetryExportStore] = None,
                 geos: Optional[List[str]] = None,
                 clock: Callable[[], float] = time.time,
                 on_synced: Optional[Callable[[str, int], None]] = None):
        self.decision_store = decision_store if decision_store is not None else DecisionStore()
        self.export_store = export_store if export_store is not None else TelemetryExportStore()
        #: geos фиксирован явно (не сканируем файловую систему сами) -- та же
        #: явность, что у остального конвейера: платформа не гадает, какие
        #: страны вообще в работе у этого клиента
        self.geos = list(geos) if geos else ["UZ"]
        self._clock = clock
        self._on_synced = on_synced
        self._thread: Optional[threading.Thread] = None
        self._stop_flag = threading.Event()

    def run_once(self) -> int:
        """Один проход по всем geos. Сбой на одной географии не должен
        останавливать остальные -- та же дисциплина изоляции, что у остальных
        демонов платформы."""
        total = 0
        for geo in self.geos:
            try:
                added = self.export_store.sync_from_decisions(self.decision_store, geo)
            except Exception:
                continue
            if added:
                total += added
                if self._on_synced:
                    self._on_synced(geo, added)
        return total

    # -- управление потоком (рантайм; тесты используют run_once() напрямую) --
    def start(self, wake_interval: float = 1800.0) -> None:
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


__all__ = ["TelemetryDaemon"]
