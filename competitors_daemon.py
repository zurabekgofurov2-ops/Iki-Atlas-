# -*- coding: utf-8 -*-
"""Автономная конкурентная разведка — третий автономный контур платформы
(первый — мировые новости, второй — интеграции клиента; Фаза D).

Без участия человека, по расписанию: проверяет мировые события (уже
собираемые контуром 24/7) на упоминания занесённых конкурентов, и снимает
структурные снимки их публичных страниц (хэш/объём — см. iki.competitors).
Тот же контракт тестируемости, что у EventsDaemon/IntegrationsDaemon:
``run_once()`` — чистая функция от инъецированных ``fetch_fn``/``events_provider``/
``clock``, без сна и без потока; ``start()``/``stop()`` — тонкая обёртка потоком."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional

from .competitors import (
    CompetitorStore, MentionStore, SnapshotStore, find_mentions, snapshot_page,
)

#: снимки публичной страницы конкурента -- раз в сутки достаточно (сайты
#: конкурентов не меняются поминутно; проверка новостных упоминаний -- на
#: каждом проходе демона, это дёшево и дедуплицируется MentionStore).
DEFAULT_SNAPSHOT_INTERVAL = 24 * 3600.0


class CompetitorsDaemon:
    """Фоновая проверка упоминаний + снимки публичных страниц -> сигналы.

    Один процесс, один экземпляр — как остальные автономные демоны платформы."""

    def __init__(self, competitor_store: Optional[CompetitorStore] = None,
                 snapshot_store: Optional[SnapshotStore] = None,
                 mention_store: Optional[MentionStore] = None,
                 fetch_fn: Optional[Callable[[str], str]] = None,
                 events_provider: Optional[Callable[[], List[Any]]] = None,
                 snapshot_interval: float = DEFAULT_SNAPSHOT_INTERVAL,
                 clock: Callable[[], float] = time.time,
                 on_signal: Optional[Callable[[Dict[str, Any]], None]] = None):
        self.competitor_store = competitor_store if competitor_store is not None else CompetitorStore()
        self.snapshot_store = snapshot_store if snapshot_store is not None else SnapshotStore()
        self.mention_store = mention_store if mention_store is not None else MentionStore()
        self.fetch_fn = fetch_fn
        self.events_provider = events_provider
        self.snapshot_interval = snapshot_interval
        self._clock = clock
        self._on_signal = on_signal
        self._last_snapshot: Dict[str, float] = {}
        self._thread: Optional[threading.Thread] = None
        self._stop_flag = threading.Event()

    def _snapshot_due(self, competitor_id: str, now: float) -> bool:
        last = self._last_snapshot.get(competitor_id)
        return last is None or (now - last) >= self.snapshot_interval

    def run_once(self) -> List[Dict[str, Any]]:
        """Один проход: упоминания по всем конкурентам (дёшево, каждый раз) +
        снимки страниц тем, у кого истекла каденция. Сбой одного конкурента
        (недоступен сайт, таймаут) не останавливает остальных."""
        now = self._clock()
        results: List[Dict[str, Any]] = []
        events = self.events_provider() if self.events_provider else []
        for c in self.competitor_store.all():
            for ev in find_mentions(c, events):
                if self.mention_store.already_seen(c.competitor_id, ev.event_id):
                    continue
                self.mention_store.record(c.competitor_id, ev)
                sig = {"type": "mention", "competitor_id": c.competitor_id,
                      "competitor_name": c.name, "event": ev.to_dict()}
                results.append(sig)
                if self._on_signal:
                    self._on_signal(sig)

            if c.public_url.strip() and self._snapshot_due(c.competitor_id, now):
                self._last_snapshot[c.competitor_id] = now
                if self.fetch_fn is None:
                    continue      # нет транспорта -- честно пропускаем, не выдумываем снимок
                try:
                    change = snapshot_page(c, self.fetch_fn, self.snapshot_store, now=now)
                except Exception:
                    continue      # сайт недоступен/таймаут -- не роняем демон
                if change is not None:
                    sig = {"type": "page_change", "competitor_id": c.competitor_id,
                          "competitor_name": c.name, **change.to_dict()}
                    results.append(sig)
                    if self._on_signal:
                        self._on_signal(sig)
        return results

    # -- управление потоком (рантайм; тесты используют run_once() напрямую) --
    def start(self, wake_interval: float = 3600.0) -> None:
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


__all__ = ["CompetitorsDaemon", "DEFAULT_SNAPSHOT_INTERVAL"]
