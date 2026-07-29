"""Scheduler (модуль 4) — детерминированное планирование обновления источников.

Решает, какие источники ПОРА обновить, исходя из их индивидуальной каденции
(интервала) и времени последнего успешного сбора. Не запускает потоков сам —
возвращает список «просроченных» источников, которые оркестратор соберёт; часы
инъектируются, поэтому решение детерминировано и тестируемо. Enterprise-каденция
без переработки ядра.
"""

from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional

from .model import SourceSpec

#: интервалы обновления по категориям, секунд (быстрые новости чаще ЦБ)
DEFAULT_INTERVALS: Dict[str, float] = {
    "international": 3600.0,       # новости — раз в час
    "central_bank": 6 * 3600.0,   # ставки/курсы — раз в 6 часов
    "analytics": 12 * 3600.0,
    "legislation": 24 * 3600.0,
    "gov_programs": 24 * 3600.0,
    "demography": 30 * 24 * 3600.0,
    "_default": 6 * 3600.0,
}


class Scheduler:
    """Планировщик обновления источников по каденции (детерминированный)."""

    def __init__(self, intervals: Optional[Dict[str, float]] = None,
                 clock: Callable[[], float] = time.time):
        self.intervals = dict(DEFAULT_INTERVALS)
        if intervals:
            self.intervals.update(intervals)
        self._last: Dict[str, float] = {}
        self._clock = clock

    def _interval(self, source: SourceSpec) -> float:
        if source.key in self.intervals:
            return self.intervals[source.key]
        return self.intervals.get(source.category, self.intervals["_default"])

    def due(self, sources: List[SourceSpec],
            now: Optional[float] = None) -> List[SourceSpec]:
        """Источники, чей интервал истёк (или ни разу не собирались)."""
        now = now if now is not None else self._clock()
        out: List[SourceSpec] = []
        for s in sources:
            last = self._last.get(s.key)
            if last is None or (now - last) >= self._interval(s):
                out.append(s)
        return out

    def mark_collected(self, source_key: str, now: Optional[float] = None) -> None:
        self._last[source_key] = now if now is not None else self._clock()

    def next_due_at(self, source: SourceSpec) -> float:
        last = self._last.get(source.key)
        return (last + self._interval(source)) if last is not None else 0.0
