"""Событие → структурная оценка влияния → тактическая рекомендация.

Второй потребитель ленты событий (первый — пользователь видит новость сразу
в ленте, см. api/server.py::GET /api/events): при совпадении с корнем
причинного графа (``iki.events.match_root``) собирается оценка влияния на
основе РЕАЛЬНОГО графа (``iki.causal.graph.CAUSAL_EDGES``) и реального
реестра открытых решений (``iki.decision.store``), в форме
:class:`iki.autoscan.Signal` — том же контракте, что уже используют
автономные сигналы «Атласа» (наблюдение/оценка/рекомендация/уверенность/
основание).

Честная граница. Это НЕ полный повторный прогон ``engine/reactive.py`` —
тот требует полной сборки популяции/сценария (см. комментарий в
``api/server.py::GET /api/market``, тот же аргумент). Здесь — структурная
оценка: какие каналы движка и какие ИЗ УЖЕ ОТКРЫТЫХ решений завязаны на
задетый корень. Количественный пересчёт конкретного решения делает
пользователь кнопкой «Пересчитать» на карточке решения (использует тот же
POST /api/analyze, что и создание решения) — здесь только приоритизация,
какие решения на это смотреть в первую очередь.

Дебаунс по корню: новостной шквал на один и тот же корень не должен плодить
пересчёт на каждую находку — см. ``Debouncer``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from .autoscan import Signal
from .causal.graph import channels_of
from .decision.store import DecisionStore
from .events import EventStore, WorldEvent


class Debouncer:
    """Не пускать повторную обработку одного корня чаще, чем раз в окно.

    Простой, детерминированный (часы инъецируются) -- та же идея, что
    LoginThrottle в api/access.py, только ключ не IP, а root_key."""

    def __init__(self, window_seconds: float = 60.0,
                 clock: Callable[[], float] = time.time):
        self._window = window_seconds
        self._clock = clock
        self._last: Dict[str, float] = {}

    def allow(self, key: str) -> bool:
        now = self._clock()
        last = self._last.get(key)
        if last is not None and (now - last) < self._window:
            return False
        self._last[key] = now
        return True


def _affected_decisions(root_key: str, decision_store: DecisionStore,
                        geos: List[str]) -> List[dict]:
    """Решения, в чьих forecast'ах фигурирует этот корень (``root_vector`` --
    аддитивное поле форекаста за ``IKI_CAUSAL``). Если причинный слой выключен
    и ``root_vector`` пуст у всех записей -- решение попадает в список тоже
    (честно шире: не умеем исключить, значит не молчим, что оно могло быть
    затронуто), это не факт причастности, а неполнота данных."""
    out = []
    for geo in geos:
        for d in decision_store.load_decisions(geo):
            for f in (d.get("forecasts") or []):
                rv = f.get("root_vector") or {}
                if root_key in rv or not rv:
                    out.append({"decision_id": d.get("id"), "geo": geo,
                               "decision_text": d.get("decision_text", "")})
                    break
    return out


def build_signal_for_event(event: WorldEvent, decision_store: Optional[DecisionStore] = None,
                           geos: Optional[List[str]] = None) -> Optional[Signal]:
    """None, если у события нет совпадения с корнем графа — нечего оценивать."""
    if not event.root_key:
        return None
    decision_store = decision_store or DecisionStore()
    geos = geos or ["UZ"]
    channels = channels_of(event.root_key)
    affected = _affected_decisions(event.root_key, decision_store, geos)
    if affected:
        rec = (f"Пересчитать {len(affected)} открытых решений, зависящих от "
              f"корня «{event.root_key}»: " +
              ", ".join(a["decision_id"] for a in affected[:5]))
        severity = "watch"
    else:
        rec = (f"Открытых решений с этим корнем сейчас нет — событие оставлено "
              f"в ленте на заметку, пересчитывать нечего.")
        severity = "info"
    return Signal(
        dimension="external",
        observation=event.headline,
        assessment=(f"Задет корень причинного графа «{event.root_key}» "
                   f"(каналы: {', '.join(channels) or '—'})."),
        recommendation=rec,
        severity=severity,
        confidence=0.5 if affected else 0.3,
        basis=[event.link] if event.link else [event.source_key])


def process_new_events(events: List[WorldEvent], store: EventStore,
                       debouncer: Debouncer,
                       decision_store: Optional[DecisionStore] = None,
                       geos: Optional[List[str]] = None) -> int:
    """Для каждого нового события с совпавшим корнем -- если дебаунс пускает,
    посчитать сигнал и дописать его к событию. Возвращает число обработанных
    (не отфильтрованных дебаунсом) событий."""
    n = 0
    for ev in events:
        if not ev.root_key:
            continue
        if not debouncer.allow(ev.root_key):
            continue
        sig = build_signal_for_event(ev, decision_store, geos)
        if sig is not None:
            store.attach_recommendation(ev.event_id, sig.to_dict())
            n += 1
    return n


__all__ = ["Debouncer", "build_signal_for_event", "process_new_events"]
