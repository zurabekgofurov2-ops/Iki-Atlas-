# -*- coding: utf-8 -*-
"""Автономные алерты + автосоздание черновиков решений — четвёртый автономный
контур платформы (первый — мировые новости, второй — интеграции клиента,
третий — конкурентная разведка; см. iki/events_daemon.py, iki/integrations_daemon.py,
iki/competitors_daemon.py).

Периодически пересчитывает прогноз/долю рынка/риск (те же чистые функции, что
и соответствующие GET-эндпоинты — раньше пересчёт был только по кнопке
«Рассчитать») и, если что-то ЗНАЧИМО изменилось с прошлого прохода, кладёт
синтетическое событие в общую ленту (``iki.events`` — не изобретаем
параллельный «алертовый» стор, лента уже умеет короткий поллинг и дедуп по
``event_id``). Критичные сигналы автономного скана (``iki.autoscan.Signal``,
``severity="critical"``) дополнительно превращаются в ЧЕРНОВИК решения
(``Decision(status="draft")``) — НЕ исполняется автоматически, только
предлагается человеку на просмотр (см. ``iki.decision.model.Decision.status``).

Тот же контракт тестируемости, что у остальных демонов: ``run_once()`` —
чистая функция от инъецированных зависимостей (``forecast_fn``/``dominance_fn``/
``resilience_fn``/``autoscan_fn`` — по образцу ``fetch_fn``/``events_provider``
у CompetitorsDaemon), без сна и потока; ``start()``/``stop()`` — тонкая
обёртка потоком.

База сравнения "было -> стало" живёт только в памяти экземпляра — так же, как
каденция ``_last_collected``/``_last_synced`` у остальных демонов не
переживает перезапуск платформы; это не потеря данных (сами прогноз/доля/риск
пересчитываются заново из персистентных хранилищ), только сброс истории
сравнения "изменилось ли с прошлого раза". Первый проход НИКОГДА не поднимает
алерт — он лишь фиксирует базу для сравнения (иначе демон при каждом
перезапуске платформы заново "открывал" бы уже известные проблемы).

Черновики решений — ИНАЧЕ: там мало одной памяти процесса. Живая проверка
поймала реальный баг: перезапуск платформы, пока сигнал ещё критичен, с одним
только `Debouncer` в памяти порождал ВТОРОЙ, почти идентичный черновик на
каждый рестарт. Поэтому у `_draft_from_critical_signals` двойной дебаунс:
дешёвый `Debouncer` в памяти (не долбить диск на повтор в рамках одного
процесса) ПЛЮС персистентная проверка `_has_open_draft` по самому реестру
решений (не плодить дубликат при перезапуске, пока сигнал не рассмотрен
человеком)."""

from __future__ import annotations

import hashlib
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set

from .autoscan import Signal
from .decision.model import Decision, MonitoringPlan, Option, OutcomeForecast, Recommendation
from .decision.store import DecisionStore
from .events import EventStore, WorldEvent
from .events_recompute import Debouncer

#: минимальное падение resilience_score между проходами, чтобы честно считать
#: его "значимым", а не шумом округления одного пересчёта
_RESILIENCE_DROP_TOL = 0.05

#: не плодить черновик решения на один и тот же критичный сигнал чаще, чем
#: раз в это окно -- тот же Debouncer, что у events_recompute.py, но ключ --
#: содержимое сигнала (dimension+observation), не корень причинного графа
_DEFAULT_DRAFT_DEBOUNCE_WINDOW = 24 * 3600.0

_WATCH_KEYS = (
    ("assets_high_risk", "актив высокого риска отказа"),
    ("assets_worsening", "актив с ухудшающимся трендом телеметрии"),
    ("suppliers_drifting", "дрейфующий поставщик (сроки/брак растут)"),
)


def _alert_event(kind: str, headline: str, summary: str, now: float,
                 recommendation: Optional[Dict[str, Any]] = None) -> WorldEvent:
    """Синтетическое событие ленты -- те же поля, что у события из RSS
    (``WorldEvent.from_news_item``), только ``source_key="alerts_daemon"``.
    ``event_id`` включает ``now``: каждое обнаруженное изменение -- новое
    отдельное происшествие, не то же самое, что дедуп новостей по ссылке."""
    eid = hashlib.sha1(f"alert:{kind}:{headline}:{now}".encode("utf-8")).hexdigest()[:16]
    return WorldEvent(event_id=eid, ts=now, headline=headline, summary=summary,
                      source_key="alerts_daemon", recommendation=recommendation)


class AlertsDaemon:
    """Фоновый пересчёт прогноза/доли рынка/риска -> алерт на значимое
    изменение, плюс автосоздание черновиков решений из критичных сигналов
    автономного скана. Человек остаётся в контуре: демон только предлагает."""

    def __init__(self, *,
                 event_store: Optional[EventStore] = None,
                 decision_store: Optional[DecisionStore] = None,
                 forecast_fn: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
                 dominance_fn: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
                 resilience_fn: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
                 autoscan_fn: Optional[Callable[[], Optional[Any]]] = None,
                 geo: str = "UZ", product_ref: str = "",
                 draft_debouncer: Optional[Debouncer] = None,
                 clock: Callable[[], float] = time.time,
                 on_alert: Optional[Callable[[WorldEvent], None]] = None,
                 on_draft: Optional[Callable[[str], None]] = None):
        self.event_store = event_store if event_store is not None else EventStore()
        self.decision_store = decision_store if decision_store is not None else DecisionStore()
        self.forecast_fn = forecast_fn
        self.dominance_fn = dominance_fn
        self.resilience_fn = resilience_fn
        self.autoscan_fn = autoscan_fn
        self.geo = geo
        self.product_ref = product_ref
        self._draft_debouncer = draft_debouncer or Debouncer(window_seconds=_DEFAULT_DRAFT_DEBOUNCE_WINDOW,
                                                              clock=clock)
        self._clock = clock
        self._on_alert = on_alert
        self._on_draft = on_draft
        # база сравнения -- только в памяти (см. модульный docstring)
        self._last_trend: Dict[str, str] = {}
        self._last_reachable: Optional[bool] = None
        self._last_resilience: Optional[float] = None
        self._last_watch: Dict[str, Optional[Set[str]]] = {k: None for k, _ in _WATCH_KEYS}
        self._thread: Optional[threading.Thread] = None
        self._stop_flag = threading.Event()

    # -- три независимых пересчёта (сбой одного не гасит остальные) --------
    def _check_forecast(self, now: float) -> List[WorldEvent]:
        if self.forecast_fn is None:
            return []
        result = self.forecast_fn()
        if not result or not result.get("forecast"):
            return []
        f = result["forecast"]
        field, trend = f.get("field"), f.get("trend")
        if not field or not trend:
            return []
        prev = self._last_trend.get(field)
        self._last_trend[field] = trend
        if prev is None or prev == trend:
            return []   # первый снимок ЭТОГО поля -- база, не алерт
        headline = f"Тренд «{field}» сменился: {prev} -> {trend}"
        sig = Signal(dimension="internal", observation=headline,
                    assessment="Сменилось направление собственного роста/выручки клиента",
                    recommendation="Открыть раздел «Прогноз» и при необходимости пересчитать решения",
                    severity="watch", confidence=0.5, basis=[f"forecast:{field}"])
        return [_alert_event("forecast_trend", headline,
                             f"Уверенность: {f.get('confidence', '?')}.", now, sig.to_dict())]

    def _check_dominance(self, now: float) -> List[WorldEvent]:
        if self.dominance_fn is None:
            return []
        result = self.dominance_fn()
        if not result or result.get("error") or not result.get("best"):
            return []
        best = result["best"]
        reachable = best.get("periods_to_threshold") is not None
        prev = self._last_reachable
        self._last_reachable = reachable
        if prev is None or prev == reachable:
            return []
        headline = ("Путь к доминированию снова достижим в горизонте расчёта" if reachable
                   else "Путь к доминированию больше не достижим в текущем горизонте")
        sig = Signal(dimension="competitors", observation=headline,
                    assessment="Изменилась достижимость порога доминирования при текущей структуре рынка",
                    recommendation="Открыть раздел «Доля рынка» и пересчитать сетку ходов",
                    severity="watch" if reachable else "critical", confidence=0.5,
                    basis=["dominance.best"])
        summary = f"Порог {result.get('threshold')}, лучший ход по цене {best.get('price_change')}."
        return [_alert_event("dominance_reachability", headline, summary, now, sig.to_dict())]

    def _check_resilience(self, now: float) -> List[WorldEvent]:
        if self.resilience_fn is None:
            return []
        result = self.resilience_fn()
        if not result:
            return []
        events: List[WorldEvent] = []
        score = result.get("resilience_score")
        prev_score = self._last_resilience
        self._last_resilience = score
        if prev_score is not None and score is not None and (prev_score - score) >= _RESILIENCE_DROP_TOL:
            headline = f"Устойчивость цепочки заметно упала: {prev_score:.2f} -> {score:.2f}"
            sig = Signal(dimension="internal", observation=headline,
                        assessment="Заметное падение устойчивости цепочки поставок/активов",
                        recommendation="Открыть раздел «Риски» и проверить активы и поставщиков",
                        severity="critical", confidence=0.6, basis=["resilience_score"])
            events.append(_alert_event("resilience_drop", headline, "", now, sig.to_dict()))

        for key, label in _WATCH_KEYS:
            current = set(result.get(key) or [])
            prev_set = self._last_watch[key]
            self._last_watch[key] = current
            if prev_set is None:
                continue   # первый снимок этого списка -- база, не алерт
            for item_id in sorted(current - prev_set):
                headline = f"Новый {label}: {item_id}"
                sig = Signal(dimension="internal", observation=headline,
                            assessment="Появился новый элемент в списке риска, которого не было на прошлом проходе",
                            recommendation="Открыть раздел «Риски»",
                            severity="watch", confidence=0.6, basis=[key])
                events.append(_alert_event(f"risk_{key}", headline, "", now, sig.to_dict()))
        return events

    def _has_open_draft(self, decision_text: str) -> bool:
        """Персистентная проверка (не только в памяти) -- переживает
        перезапуск платформы. Найдено вживую: `Debouncer` держит окно только
        в памяти процесса, поэтому перезапуск сервера, пока сигнал всё ещё
        критичен, порождал ВТОРОЙ, почти идентичный черновик -- реестр решений
        сам по себе не был источником правды о том, что черновик уже создан."""
        return any(d.get("status") == "draft" and d.get("decision_text") == decision_text
                  for d in self.decision_store.load_decisions(self.geo))

    def _draft_from_critical_signals(self, now: float) -> List[str]:
        """Критичные сигналы автономного скана -> ЧЕРНОВИК решения. Двойной
        дебаунс: сначала дешёвый (`Debouncer`, в памяти -- не долбить диск на
        каждый повтор в рамках одного процесса), затем персистентный
        (`_has_open_draft` -- не плодить дубликат при перезапуске платформы,
        пока тот же сигнал ещё не рассмотрен человеком)."""
        if self.autoscan_fn is None:
            return []
        report = self.autoscan_fn()
        if not report:
            return []
        created: List[str] = []
        for sig in report.signals:
            if sig.severity != "critical":
                continue
            if not self._draft_debouncer.allow(f"{sig.dimension}:{sig.observation}"):
                continue
            decision_text = f"[{sig.dimension}] {sig.observation}"
            if self._has_open_draft(decision_text):
                continue
            option = Option(key="review_signal", label="Проверить сигнал")
            forecast = OutcomeForecast(option_key="review_signal", yes_rate=sig.confidence,
                                       equilibrium_yes_rate=sig.confidence, static_yes_rate=sig.confidence,
                                       confidence=sig.confidence, note=sig.assessment)
            recommendation = Recommendation(chosen_option="review_signal", confidence=sig.confidence,
                                            ranking=["review_signal"], note=sig.recommendation)
            decision = Decision(
                id=Decision.new_id(), created_at=now, geo=self.geo,
                product_ref=self.product_ref, decision_text=decision_text,
                options=[option], forecasts=[forecast], recommendation=recommendation,
                monitoring=MonitoringPlan(), status="draft")
            did = self.decision_store.append_decision(decision)
            created.append(did)
            if self._on_draft:
                self._on_draft(did)
        return created

    def run_once(self) -> Dict[str, Any]:
        """Один проход: три независимых пересчёта (сбой одного -- try/except
        внутри, не гасит остальные) + автосоздание черновиков решений."""
        now = self._clock()
        alerts: List[WorldEvent] = []
        for check in (self._check_forecast, self._check_dominance, self._check_resilience):
            try:
                alerts.extend(check(now))
            except Exception:
                continue
        for ev in alerts:
            self.event_store.add_if_new(ev)
            if self._on_alert:
                self._on_alert(ev)
        try:
            drafts = self._draft_from_critical_signals(now)
        except Exception:
            drafts = []
        return {"alerts": [e.to_dict() for e in alerts], "drafts": drafts}

    # -- управление потоком (рантайм; тесты используют run_once() напрямую) --
    def start(self, wake_interval: float = 900.0) -> None:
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


__all__ = ["AlertsDaemon"]
