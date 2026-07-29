"""Мост движка Iki на общий privacy-фундамент iki_core (перенос платформы).

Iki моделирует реакцию рынка на СИНТЕТИЧЕСКОЙ популяции (реальных людей нет) и выдаёт
обезличенные агрегаты — доля принятия `yes_rate` по гео и по сегментам популяции.
Этот модуль приводит их к общему `CanonicalEvent` и проводит через ЕДИНЫЙ контур
iki_core в ОБЩИЙ накопитель объединённой системы (класс `ANONYMOUS_OPERATIONAL` —
субъекта нет, согласие не требуется).

Так рыночный сигнал мозга Iki вливается в ту же витрину, что физический (видео/аудио)
и цифровой (телефоны) слои — и участвует в кросс-слойной корреляции уровня 2.

iki_core — опциональная зависимость (ленивый импорт): без неё движок Iki работает как
прежде, мост просто не задействуется.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, List, Optional


def report_to_market_signals(report, *, metric: str = "yes_rate",
                             include_segments: bool = True,
                             occurred_at: Optional[datetime] = None) -> List:
    """`Report` движка Iki → список общих `CanonicalEvent` (рыночные сигналы).

    Читает РЕАЛЬНЫЕ поля результата: `report.geo`, `report.aggregates[0].yes_rate` и
    разбивку `report.aggregates[0].segments[dim][i].{name, yes_rate}`. Верхний уровень
    идёт как сегмент "ALL", далее — по каждому сегменту популяции."""
    from iki_core.events import adapters

    aggregates = getattr(report, "aggregates", None) or []
    if not aggregates:
        return []
    geo = getattr(report, "geo", "UNKNOWN")
    base = aggregates[0]
    events = [adapters.from_market_signal(geo=geo, metric=metric,
                                          value=float(base.yes_rate), segment="ALL",
                                          occurred_at=occurred_at)]
    if include_segments:
        for _dim, stats in (getattr(base, "segments", None) or {}).items():
            for s in stats:
                events.append(adapters.from_market_signal(
                    geo=geo, metric=metric, value=float(s.yes_rate),
                    segment=s.name, occurred_at=occurred_at))
    return events


def extra_metric_signals(report, *, occurred_at: Optional[datetime] = None) -> List:
    """Дополнительные обезличенные метрики рынка, если движок их посчитал:
    равновесная доля принятия (`dynamics.final_yes`) и ценовая эластичность
    (`calibration.elasticity_calibrated`). Пусто, если соответствующие подсистемы
    выключены."""
    from iki_core.events import adapters

    geo = getattr(report, "geo", "UNKNOWN")
    out: List = []
    dyn = getattr(report, "dynamics", None)
    if isinstance(dyn, dict) and dyn.get("final_yes") is not None:
        out.append(adapters.from_market_signal(geo=geo, metric="final_yes",
                                               value=float(dyn["final_yes"]), segment="ALL",
                                               occurred_at=occurred_at))
    cal = getattr(report, "calibration", None)
    if isinstance(cal, dict) and cal.get("elasticity_calibrated") is not None:
        out.append(adapters.from_market_signal(geo=geo, metric="elasticity",
                                               value=float(cal["elasticity_calibrated"]),
                                               segment="ALL", occurred_at=occurred_at))
    return out


def build_unified_pipeline(*, k: int = 5, bucket_seconds: float | None = None):
    """Единый контур iki_core для обезличенных рыночных сигналов Iki."""
    from datetime import timezone

    from iki_core.consent.gate import ConsentGate, InMemoryConsentStore
    from iki_core.pipeline import UnifiedPipeline
    from iki_core.pseudonymize.core import KeyEpoch, Pseudonymizer
    from iki_core.sink.sink import GlobalSink

    gate = ConsentGate(InMemoryConsentStore({}))
    pseudo = Pseudonymizer([KeyEpoch("iki", b"iki-market-epoch",
                                     datetime(2020, 1, 1, tzinfo=timezone.utc))])
    sink = GlobalSink(k=k, bucket_seconds=bucket_seconds)
    return UnifiedPipeline(consent_gate=gate, pseudonymizer=pseudo, sink=sink)


def route_report(report, service=None, *, include_extra: bool = True,
                 occurred_at: Optional[datetime] = None) -> int:
    """Провести все рыночные сигналы отчёта в ОБЩИЙ накопитель (единый инстанс).
    `service` — `AccumulatorService`; по умолчанию берётся общий `get_accumulator()`.
    Возвращает число принятых сигналов."""
    if service is None:
        from iki_core.service import get_accumulator      # ленивый импорт опц. зависимости
        service = get_accumulator()
    signals: Iterable = report_to_market_signals(report, occurred_at=occurred_at)
    if include_extra:
        signals = list(signals) + extra_metric_signals(report, occurred_at=occurred_at)
    ingested = 0
    for ev in signals:
        if service.ingest(ev).ingested:
            ingested += 1
    return ingested
