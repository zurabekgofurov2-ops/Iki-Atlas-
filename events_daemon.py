"""Первый по-настоящему автономный контур платформы: фоновый демон сбора
мировых событий, работающий без единого HTTP-запроса пользователя.

До этого модуля единственным фоновым потоком во всей платформе был
``api/server.py::_sweeper`` -- раз в час чистит просроченные отчёты, ничего
не анализирует. Здесь -- то, что описал владелец: цикл, который сам решает,
когда пора собирать новости (по каденции категории источника -- та же идея,
что ``wde/scheduler.py``, но без завязки на его типы: источники здесь --
``worldnews.NewsSource``, не ``wde.model.SourceSpec``), складывает находки в
Event Store и (см. ``iki.events_recompute``) ставит их на пересчёт.

Тестируемость: ``run_once()`` -- чистая функция от инъецированных
``fetch_fn``/``clock``, без сна и без потока -- вызывается в тестах напрямую.
``start()``/``stop()`` -- тонкая обёртка потоком поверх неё, для рантайма.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Dict, List, Optional, Sequence

from .events import EventStore, WorldEvent
from .worldnews import NewsSource, collect_news

#: интервалы обновления по категориям источника, секунд -- те же значения и
#: та же идея, что DEFAULT_INTERVALS в wde/scheduler.py (быстрые новости чаще
#: госпрограмм), просто отдельная от него реализация (разные типы источников).
DEFAULT_INTERVALS: Dict[str, float] = {
    "international": 3600.0,
    "central_bank": 6 * 3600.0,
    "analytics": 12 * 3600.0,
    "demography": 30 * 24 * 3600.0,
    "_default": 6 * 3600.0,
}


class EventsDaemon:
    """Фоновый сборщик новостей -> Event Store. Один процесс, один экземпляр."""

    def __init__(self, sources: Sequence[NewsSource],
                 fetch_fn: Callable[[str], str],
                 store: Optional[EventStore] = None,
                 intervals: Optional[Dict[str, float]] = None,
                 clock: Callable[[], float] = time.time,
                 on_new_event: Optional[Callable[[WorldEvent], None]] = None):
        self.sources = list(sources)
        self.fetch_fn = fetch_fn
        self.store = store if store is not None else EventStore()
        self.intervals = dict(intervals) if intervals else dict(DEFAULT_INTERVALS)
        self._clock = clock
        self._last_collected: Dict[str, float] = {}
        self._on_new_event = on_new_event
        self._thread: Optional[threading.Thread] = None
        self._stop_flag = threading.Event()

    def _interval_for(self, source: NewsSource) -> float:
        return self.intervals.get(source.category, self.intervals["_default"])

    def _due_sources(self) -> List[NewsSource]:
        now = self._clock()
        due = []
        for s in self.sources:
            last = self._last_collected.get(s.key)
            if last is None or (now - last) >= self._interval_for(s):
                due.append(s)
        return due

    def run_once(self) -> List[WorldEvent]:
        """Один проход: собрать с источников, чей интервал истёк, записать
        новые события. Возвращает СПИСОК НОВЫХ событий этого прохода (для
        дальнейшей передачи на пересчёт -- см. iki.events_recompute)."""
        due = self._due_sources()
        if not due:
            return []
        now = self._clock()
        items = collect_news(due, self.fetch_fn)
        new_events: List[WorldEvent] = []
        for item in items:
            ev = WorldEvent.from_news_item(item)
            if self.store.add_if_new(ev):
                new_events.append(ev)
                if self._on_new_event:
                    self._on_new_event(ev)
        for s in due:
            self._last_collected[s.key] = now
        return new_events

    # -- управление потоком (рантайм; тесты используют run_once() напрямую) --
    def start(self, wake_interval: float = 60.0) -> None:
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


__all__ = ["EventsDaemon", "DEFAULT_INTERVALS"]
