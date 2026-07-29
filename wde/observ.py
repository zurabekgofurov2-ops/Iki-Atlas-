"""Наблюдаемость WDE: структурные события + счётчики метрик (инварианты 5, Monitoring/Logging/Observability).

Лёгкий инъектируемый sink: каждая стадия конвейера эмитит структурное событие и
инкрементит счётчики. По умолчанию события копятся в память (детерминированно,
без записи в консоль — для тестов), но sink можно подменить на файловый/сетевой
без изменения бизнес-логики. Никаких скрытых зависимостей, полный аудит-след.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class Event:
    stage: str
    kind: str                    # start | ok | error | metric
    detail: Dict[str, Any] = field(default_factory=dict)
    at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {"stage": self.stage, "kind": self.kind, "detail": self.detail,
                "at": self.at}


class Observer:
    """Сборщик событий и метрик конвейера WDE."""

    def __init__(self, sink: Optional[Callable[[Event], None]] = None,
                 clock: Callable[[], float] = time.time):
        self.events: List[Event] = []
        self.counters: Dict[str, float] = {}
        self.timings: Dict[str, float] = {}
        self._sink = sink
        self._clock = clock

    def emit(self, stage: str, kind: str, **detail: Any) -> None:
        ev = Event(stage=stage, kind=kind, detail=detail, at=self._clock())
        self.events.append(ev)
        if self._sink is not None:
            self._sink(ev)

    def incr(self, name: str, by: float = 1.0) -> None:
        self.counters[name] = self.counters.get(name, 0.0) + by
        self.emit("metric", "metric", name=name, value=self.counters[name])

    def timing(self, name: str, seconds: float) -> None:
        self.timings[name] = self.timings.get(name, 0.0) + seconds

    def snapshot(self) -> Dict[str, Any]:
        """Сводка наблюдаемости прогона (метрики + число событий)."""
        return {"counters": dict(self.counters),
                "timings": {k: round(v, 4) for k, v in self.timings.items()},
                "events": len(self.events)}
