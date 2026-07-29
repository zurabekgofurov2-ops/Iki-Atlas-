# -*- coding: utf-8 -*-
"""Прогнозирование спроса/выручки — отдельный контур поверх ЛЕДЖЕРА ПРИЁМА
интеграций (``iki.integrations.store.IntegrationStore.ingest_log``), за флагом
``IKI_FORECAST``.

Отличие от остального: сценарный анализ (А1-А10, ``POST /api/analyze``) —
разовый прогон "что если", а реактивная рыночная симуляция (``engine/reactive.py``)
считает равновесие конкурентов, не будущее самого бизнеса. Здесь — честный
прогноз ВПЕРЁД по СОБСТВЕННОМУ временному ряду клиента, который платформа сама
накапливает: каждый проход синхронизации (ручной или автономный демон,
``iki/integrations_daemon.py``) добавляет новые записи в ``ingest.ndjson`` со
своим ``fetched_at`` — это и есть история периодов, без отдельного экспорта
от клиента.

Модель — линейная регрессия по методу наименьших квадратов (не ARIMA/Prophet/
нейросеть — детерминированно, без внешних зависимостей, интерпретируемо, как и
весь Iki; для 3-30 периодов типичного бизнес-ряда линейный тренд — разумный
базовый прогноз, который честно не претендует на большее). Доверительная
полоса — грубая, по стандартному отклонению остатков (не полный learned
интервал с поправкой на неопределённость параметров) — так и указано в note.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

#: записи одного прохода синхронизации приходят с fetched_at, отличающимся на
#: доли секунды (см. IntegrationHub.sync — часы вызываются НА КАЖДУЮ строку, не
#: один раз на пакет) — группируем в один период, если разрыв меньше этого окна
_PERIOD_EPSILON = 5.0

#: меньше периодов — тренд технически посчитать можно, но он ничего не значит
#: (через 2 точки всегда идеальная прямая) — честно отказываем, не выдумываем
_MIN_PERIODS_FOR_TREND = 3

#: минимум ПОЛНЫХ циклов на кандидатный период — 2 цикла делают "сезонность"
#: неотличимой от подгонки под единственное наблюдение на фазу; 3 даёт паттерну
#: хоть немного усредниться по шуму, прежде чем ему поверить
_MIN_CYCLE_OBSERVATIONS = 3

#: доля дисперсии остатков (после вычитания линейного тренда), которую должен
#: объяснять периодический паттерн, чтобы честно называться "обнаруженной"
#: сезонностью, а не переобучением на шум
_SEASONALITY_EXPLAINED_THRESHOLD = 0.5

#: если тренд и так объясняет практически всю дисперсию (остатки ~0), то
#: вопрос "сезонность или шум" бессмысленен -- пояснять больше нечего
_SEASONALITY_MIN_RESIDUAL_VARIANCE = 1e-6


def _detect_seasonality(residuals: List[float]) -> Optional[Dict[str, Any]]:
    """Ищет ПОВТОРЯЮЩИЙСЯ паттерн в остатках линейного тренда — перебором
    кандидатных периодов, каждому из которых нужно ≥``_MIN_CYCLE_OBSERVATIONS``
    полных циклов, иначе "сезонность" была бы неотличима от подгонки под
    единственное наблюдение на фазу. Для каждого кандидата — среднее остатка
    по фазе, доля объяснённой дисперсии как критерий отбора. Возвращает лучший
    кандидат ИЛИ None, если данных недостаточно даже для первой попытки, или
    остатки уже практически нулевые (линейный тренд и так объяснил всё —
    сравнивать разложение шума не с чем)."""
    n = len(residuals)
    if n < _MIN_CYCLE_OBSERVATIONS * 2:
        return None
    ss_tot = sum(r * r for r in residuals)
    if ss_tot < _SEASONALITY_MIN_RESIDUAL_VARIANCE * max(1.0, n):
        return None
    best: Optional[Dict[str, Any]] = None
    for period in range(2, n // _MIN_CYCLE_OBSERVATIONS + 1):
        phases: List[List[float]] = [[] for _ in range(period)]
        for i, r in enumerate(residuals):
            phases[i % period].append(r)
        if any(len(p) < _MIN_CYCLE_OBSERVATIONS for p in phases):
            continue
        phase_means = [sum(p) / len(p) for p in phases]
        predicted = [phase_means[i % period] for i in range(n)]
        ss_res = sum((r - p) ** 2 for r, p in zip(residuals, predicted))
        explained = max(0.0, 1.0 - ss_res / ss_tot)
        if best is None or explained > best["explained"]:
            best = {"period": period, "explained": explained, "phase_means": phase_means}
    return best


def _bucket_periods(records: List[Dict[str, Any]], field: str) -> List[Tuple[float, float]]:
    """Свернуть леджер приёма в хронологический ряд ``(момент, сумма поля)`` —
    по одной точке на КАЖДЫЙ проход синхронизации (не на строку)."""
    pts: List[Tuple[float, float]] = []
    for r in records:
        props = r.get("props") if isinstance(r, dict) else None
        if not isinstance(props, dict):
            continue
        v = props.get(field)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        t = r.get("fetched_at")
        if not isinstance(t, (int, float)):
            continue
        pts.append((float(t), float(v)))
    pts.sort(key=lambda p: p[0])
    periods: List[List[float]] = []
    for t, v in pts:
        if periods and t - periods[-1][0] <= _PERIOD_EPSILON:
            periods[-1][1] += v
        else:
            periods.append([t, v])
    return [(t, v) for t, v in periods]


def _linear_fit(ys: List[float]) -> Tuple[float, float, float]:
    """МНК-регрессия y = a + b*x по равноотстоящим индексам x=0..n-1.

    Возвращает (свободный член, наклон/период, R²)."""
    n = len(ys)
    xs = list(range(n))
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    b = sxy / sxx if sxx > 0 else 0.0
    a = my - b * mx
    if sxx == 0:
        return a, b, 0.0
    pred = [a + b * x for x in xs]
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, pred))
    ss_tot = sum((y - my) ** 2 for y in ys) or 1e-9
    r2 = max(0.0, 1.0 - ss_res / ss_tot)
    return a, b, r2


def forecast_series(periods: List[Tuple[float, float]], horizon: int = 3) -> Dict[str, Any]:
    """Прогноз на ``horizon`` периодов вперёд по хронологическому ряду
    ``(момент, значение)``. Честная деградация: < ``_MIN_PERIODS_FOR_TREND``
    точек — прогноз не строится вовсе (не выдумываем тренд по двум точкам)."""
    n = len(periods)
    if n < _MIN_PERIODS_FOR_TREND:
        return {"forecast": [], "history_points": n, "confidence": "none", "trend": "неизвестен",
                "note": (f"недостаточно истории для прогноза (нужно ≥{_MIN_PERIODS_FOR_TREND} "
                         f"периодов синхронизации, накоплено {n}) — подключите источник и "
                         "дождитесь ещё нескольких проходов синхронизации"),
                "seasonality": {"detected": False, "period": None, "strength": 0.0,
                                "note": "недостаточно истории даже для тренда, не то что для сезонности"}}
    ys = [v for _, v in periods]
    a, b, r2 = _linear_fit(ys)
    residuals = [y - (a + b * x) for x, y in enumerate(ys)]
    last_t = periods[-1][0]
    gaps = sorted(periods[i][0] - periods[i - 1][0] for i in range(1, n))
    step = gaps[len(gaps) // 2] if gaps else 0.0   # медиана интервалов — устойчивее к редким выбросам

    season = _detect_seasonality(residuals)
    seasonal = season is not None and season["explained"] >= _SEASONALITY_EXPLAINED_THRESHOLD
    if seasonal:
        period = season["period"]
        phase_means = season["phase_means"]
        deseasoned = [r - phase_means[i % period] for i, r in enumerate(residuals)]
        resid_std = (sum(r * r for r in deseasoned) / n) ** 0.5
        seasonality = {
            "detected": True, "period": period, "strength": round(season["explained"], 3),
            "note": (f"повторяющийся паттерн с периодом {period} объясняет "
                     f"{season['explained'] * 100:.0f}% дисперсии остатков после вычитания "
                     "тренда — прогноз скорректирован на сезонную фазу."),
        }
    else:
        resid_std = (sum(r * r for r in residuals) / n) ** 0.5
        seasonality = {
            "detected": False, "period": None,
            "strength": round(season["explained"], 3) if season else 0.0,
            "note": ("недостаточно полных циклов, чтобы честно отличить сезонность от шума"
                     if season is None else
                     "повторяющийся паттерн есть, но не настолько сильный, чтобы честно "
                     "называть его сезонностью — прогноз использует только линейный тренд"),
        }

    points = []
    for h in range(1, horizon + 1):
        x = n - 1 + h
        y = a + b * x
        if seasonal:
            y += season["phase_means"][x % season["period"]]
        points.append({
            "period_ahead": h,
            "at": round(last_t + step * h, 3) if step else None,
            "value": round(y, 2),
            "low": round(y - 1.96 * resid_std, 2),
            "high": round(y + 1.96 * resid_std, 2),
        })

    if n < 6 or r2 < 0.3:
        confidence = "low"
    elif n < 12 or r2 < 0.6:
        confidence = "medium"
    else:
        confidence = "high"

    noise_floor = resid_std * 0.1
    trend = "растёт" if b > noise_floor else ("падает" if b < -noise_floor else "стабилен")

    note = (f"тренд по {n} периодам синхронизации, R²={r2:.2f}. Полоса — грубая оценка "
            "по разбросу остатков (±1.96σ), не полный доверительный интервал с поправкой "
            "на неопределённость параметров.")
    if confidence == "low":
        note = f"мало истории/высокий разброс (R²={r2:.2f}) — прогноз ориентировочный. " + note

    return {"forecast": points, "history_points": n, "confidence": confidence, "trend": trend,
            "slope_per_period": round(b, 4), "r2": round(r2, 3), "note": note,
            "seasonality": seasonality}


def forecastable_fields(integration_store: Any, binding_id: Optional[str] = None) -> List[str]:
    """Какие числовые поля вообще накоплены в истории приёма — то, что в
    принципе можно прогнозировать (для выпадающего списка в интерфейсе)."""
    fields = set()
    for r in integration_store.ingest_log(binding_id):
        props = r.get("props") if isinstance(r, dict) else None
        if not isinstance(props, dict):
            continue
        for k, v in props.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                fields.add(k)
    return sorted(fields)


def forecast_field(integration_store: Any, field: str, binding_id: Optional[str] = None,
                   horizon: int = 3) -> Dict[str, Any]:
    """Прогноз конкретного числового поля по накопленной истории приёма —
    точка входа для ``GET /api/forecast``."""
    periods = _bucket_periods(integration_store.ingest_log(binding_id), field)
    result = forecast_series(periods, horizon=horizon)
    result["field"] = field
    return result


def forecast_fields(integration_store: Any, fields: Optional[List[str]] = None,
                    binding_id: Optional[str] = None, horizon: int = 3) -> Dict[str, Any]:
    """Совместный прогноз НЕСКОЛЬКИХ полей одним вызовом — вместо переключения
    по одному полю через дропдаун, клиент получает согласованную картину сразу
    по всем метрикам бизнеса (выручка/юниты/маржа и т.д.) на один и тот же
    момент. Каждое поле по-прежнему оценивается НЕЗАВИСИМО (``forecast_series``
    на свой собственный ряд) — совместность здесь про единый снимок для всех
    полей разом, а не про выдуманную межпольную корреляцию, которую линейная
    регрессия по одному ряду честно обосновать не может.

    ``fields=None`` — прогноз по ВСЕМ числовым полям, найденным в истории.
    Неизвестные поля (нет в истории приёма) молча отфильтровываются — та же
    честная деградация, что и у одиночного `forecast_field` при нуле точек."""
    all_fields = forecastable_fields(integration_store, binding_id)
    wanted = all_fields if fields is None else [f for f in fields if f in all_fields]
    forecasts = {f: forecast_field(integration_store, f, binding_id, horizon=horizon)
                for f in wanted}
    return {"fields": all_fields, "forecasts": forecasts}


__all__ = ["forecast_series", "forecastable_fields", "forecast_field", "forecast_fields"]
