# -*- coding: utf-8 -*-
"""Путь к доле рынка / доминированию — за флагом ``IKI_DOMINANCE``.

Не новая модель прогноза — многопериодное использование уже существующего
реактивного движка (``engine/reactive.py``, тот же, что стоит за
``GET /api/market`` и ``autoscan.py::_scan_competitors``): конкуренты отвечают
best-response'ом на каждом периоде, поэтому «путь к доминированию» — это
честная ТРАЕКТОРИЯ равновесия во времени (``our_share_traj``), а не наивная
линейная экстраполяция текущей доли вперёд. Наивная экстраполяция игнорирует,
что конкуренты меняют цену В ОТВЕТ — ценовая война может СЪЕСТЬ выигрыш от
демпинга, а не закрепить его; это и проверяет сетка ходов ниже (см.
``path_to_dominance``).

**Две независимые оси, честно не смешиваются в одно число:**

1. Доля рынка — относительно смоделированных/реально отслеживаемых
   конкурентов (Nash/реактивное равновесие).
2. Собственный рост — тренд по РЕАЛЬНЫМ данным клиента (см. ``iki.forecast``).

Рост выручки в абсолюте и рост ДОЛИ — разные вещи: можно расти самому и при
этом терять долю, если рынок в целом растёт быстрее вас. Смешивать их в один
«индекс монополии» было бы нечестно — они передаются раздельно.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

#: сетка ходов по СВОЕЙ цене для проверки рычагов — симметричный диапазон
#: ±15%, достаточно широкий, чтобы поймать и демпинг, и премиализацию, но не
#: настолько, чтобы уйти в нереалистичные крайности.
DEFAULT_PRICE_GRID: Tuple[float, ...] = (-0.15, -0.10, -0.05, 0.0, 0.05, 0.10, 0.15)

#: сетка ходов по ВТОРОМУ рычагу — маркетинг/качество, не цена. Двигает
#: базовую привлекательность продукта (a0) через уже существующий в движке
#: хук ``book_overlay`` (см. ``engine/reactive.py`` -- аддитив к ``a0_shift``,
#: тот же механизм, которым книжная state-динамика "давит" на агентов, здесь
#: держим его ПОСТОЯННЫМ на весь горизонт, а не по книжной кривой). Масштаб
#: подобран не произвольно: естественный разброс a0_shift от рыночного
#: сентимента -- ``_MU * sentiment`` с sentiment∈[-1,1], _MU=0.20 (см.
#: ``engine/market_game.py``) -- то есть до ±0.20; сетка ±0.10 сопоставима по
#: порядку величины, не выдумана с потолка.
DEFAULT_MARKETING_GRID: Tuple[float, ...] = (-0.10, -0.05, 0.0, 0.05, 0.10)

#: доля рынка по умолчанию, которая считается "доминированием" — не
#: юридическое определение монополии (это решает регулятор), а рабочий порог
#: для честной оценки "далеко ли путь"
DEFAULT_THRESHOLD = 0.5

#: цена-заглушка, если у клиента нет узнаваемого ценового поля в истории
#: приёма интеграций — то же значение, что было ЕДИНСТВЕННЫМ до привязки к
#: реальным данным (обратная совместимость: нет интеграций -> ничего не меняется)
_FALLBACK_BASE_PRICE = 6_000_000.0

#: имена полей в истории приёма, которые кандидаты на "текущую цену" клиента,
#: в порядке предпочтения — платформа не диктует клиенту схему интеграции,
#: поэтому пробуем несколько разумных вариантов именования вместо одного
#: жёстко зашитого
_PRICE_FIELD_CANDIDATES: Tuple[str, ...] = ("price", "avg_price", "unit_price",
                                            "average_price", "aov")

#: тот же порядок величины, что ``forecast.py::_PERIOD_EPSILON`` -- строки
#: одного прохода синхронизации приходят с ``fetched_at``, отличающимся на
#: доли секунды, а не строго одинаковым
_LATEST_SNAPSHOT_EPSILON = 5.0


def resolve_base_price(ingest_records: List[Dict[str, Any]]) -> Tuple[float, str]:
    """Базовая цена для симуляции — из САМОГО СВЕЖЕГО прохода синхронизации
    клиента (см. ``server.py::/api/dominance``, вызывается с
    ``IntegrationStore.ingest_log()``), если там есть узнаваемое ценовое поле,
    либо его можно честно вывести как revenue/units за тот же проход. Ничего
    не найдено — честный откат на заглушку, результат несёт ИСТОЧНИК
    (стеклянный ящик, не молчаливое допущение о том, откуда взялась цена)."""
    times = [r.get("fetched_at") for r in ingest_records
            if isinstance(r, dict) and isinstance(r.get("fetched_at"), (int, float))]
    if not times:
        return _FALLBACK_BASE_PRICE, "заглушка (нет истории приёма интеграций)"
    latest_t = max(times)
    snapshot: Dict[str, Any] = {}
    for r in ingest_records:
        if not isinstance(r, dict):
            continue
        t, props = r.get("fetched_at"), r.get("props")
        if (isinstance(t, (int, float)) and isinstance(props, dict)
                and latest_t - t <= _LATEST_SNAPSHOT_EPSILON):
            snapshot.update(props)

    for field in _PRICE_FIELD_CANDIDATES:
        v = snapshot.get(field)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return float(v), f"поле «{field}» из последнего прохода синхронизации"

    revenue, units = snapshot.get("revenue"), snapshot.get("units")
    if (isinstance(revenue, (int, float)) and not isinstance(revenue, bool)
            and isinstance(units, (int, float)) and not isinstance(units, bool) and units > 0):
        return float(revenue) / float(units), "revenue/units из последнего прохода синхронизации"

    return _FALLBACK_BASE_PRICE, "заглушка (нет узнаваемого ценового поля в истории приёма)"


@dataclass
class LeverResult:
    """Итог одной проверки хода по цене — полная траектория доли, не только
    финальная точка (для графика в интерфейсе)."""

    price_change: float
    trajectory: List[float]
    final_share: float
    periods_to_threshold: Optional[int]
    eq_type: str

    def to_dict(self) -> Dict[str, Any]:
        return {"price_change": self.price_change,
                "trajectory": [round(x, 4) for x in self.trajectory],
                "final_share": round(self.final_share, 4),
                "periods_to_threshold": self.periods_to_threshold,
                "eq_type": self.eq_type}


@dataclass
class MarketingLeverResult:
    """Итог проверки ВТОРОГО рычага — маркетинг/качество (сдвиг ``a0_shift``),
    цена при этом держится на базовом уровне. Та же форма, что ``LeverResult``,
    чтобы UI мог переиспользовать один и тот же рендер графика траектории."""

    a0_shift: float
    trajectory: List[float]
    final_share: float
    periods_to_threshold: Optional[int]
    eq_type: str

    def to_dict(self) -> Dict[str, Any]:
        return {"a0_shift": self.a0_shift,
                "trajectory": [round(x, 4) for x in self.trajectory],
                "final_share": round(self.final_share, 4),
                "periods_to_threshold": self.periods_to_threshold,
                "eq_type": self.eq_type}


def _periods_to_threshold(traj: List[float], threshold: float) -> Optional[int]:
    for i, v in enumerate(traj):
        if v >= threshold:
            return i
    return None   # честно "не достигает в горизонте", не выдумываем период


#: продукт-заглушка, если у клиента не задан профиль/включённые продукты --
#: то же поведение, что было ЕДИНСТВЕННЫМ до привязки к профилю (обратная
#: совместимость: пустой профиль -> ничего не меняется).
_FALLBACK_PRODUCT_REF = "goods_normal"


def _resolve_product(product_ref: Optional[str]):
    """Продукт для симуляции — явный ``product_ref`` побеждает; неизвестный
    ключ (опечатка/устаревший каталог) — честный откат на заглушку, не падаем."""
    from .engine.products import get_product
    ref = product_ref or _FALLBACK_PRODUCT_REF
    try:
        return get_product(ref), ref
    except KeyError:
        return get_product(_FALLBACK_PRODUCT_REF), _FALLBACK_PRODUCT_REF


def _share_trajectory(price_change: float, geo: str, periods: int, sample_size: int,
                      real_firms: Optional[List[Dict[str, Any]]], n_competitors: int,
                      seed: int, product_ref: Optional[str] = None,
                      base_price: float = _FALLBACK_BASE_PRICE,
                      marketing_shift: float = 0.0) -> Tuple[List[float], str]:
    """Один прогон реактивной симуляции с ФИКСИРОВАННЫМ на весь горизонт ходом
    по своей цене (``price_change``) — рычаг; конкуренты отвечают каждый период.

    Параллель с ``autoscan.py::reactive_competitors`` (тот же движок, тот же
    вызов), но здесь параметризован ход по цене и возвращается ПОЛНАЯ
    траектория доли, а не только финальная точка сводки.

    ``product_ref`` — реальный продукт КЛИЕНТА (см. ``path_to_dominance`` и
    ``server.py::/api/dominance`` — резолвится из ``ClientProfileStore``), не
    жёстко зашитая заглушка "goods_normal" на всех подряд. ``base_price`` —
    РЕАЛЬНАЯ цена клиента (см. ``resolve_base_price``), не жёстко зашитое
    число. ``marketing_shift`` — ВТОРОЙ рычаг (маркетинг/качество, не цена):
    постоянный на весь горизонт аддитив к базовой привлекательности продукта
    (``a0_shift``) через уже существующий в движке хук ``book_overlay`` (см.
    docstring ``DEFAULT_MARKETING_GRID``); 0.0 — рычаг не проверяется, путь и
    арифметика байт-в-байт как раньше."""
    from .geo import get_geography
    from .population.generator import generate_population
    from .models import Scenario
    from .engine.market_models import MarketConfig
    from .engine.reactive import simulate_reactive, firms_from_intake
    from .engine.social import build_graph

    prod, resolved_ref = _resolve_product(product_ref)
    g = get_geography(geo)
    irm = {r: info[1] for r, info in g.regions.items()}
    agents = generate_population(g, sample_size, 3)
    scen = Scenario(product=prod.family, product_ref=resolved_ref,
                    price_change=price_change, price=base_price, payment=0)
    cfg = MarketConfig()
    numeric = {"market.competitors": real_firms} if real_firms else {"market.n_competitors": n_competitors}
    state, firms, reg = firms_from_intake(numeric, None, prod, scen, cfg, True)
    sg = build_graph(agents, seed)
    book_overlay = (lambda t, st, dp: marketing_shift) if marketing_shift else None
    eq = simulate_reactive(agents, scen, prod, state, firms, reg, cfg, irm, sg,
                           periods=periods, seed=seed, book_overlay=book_overlay)
    return list(eq.our_share_traj), eq.equilibrium_type


def _market_structure_snapshot(real_firms: Optional[List[Dict[str, Any]]],
                               n_competitors: int) -> Dict[str, Any]:
    """Статическая структура рынка (лёгкая ценовая игра до Нэша, тот же решатель,
    что ``autoscan.py::nash_competitors``) — концентрация (HHI) конкурентов ДО
    многопериодной динамики. Отдельный, быстрый снимок «насколько рынок
    раздроблен» — не результат реактивной симуляции выше."""
    import numpy as np
    from .engine.market_game import best_response, market_share
    from .engine.market_models import FirmSpec, MarketConfig, RegulatorSpec
    from .engine.reactive import build_competitors, synthesize_competitors

    cfg = MarketConfig()
    reg = RegulatorSpec()
    our_price = 1.0
    ours = FirmSpec(firm_id="ours", label="Вы", is_ours=True, price0=our_price,
                    cost=0.6, grid=(our_price,), weight=1.0, objective="profit")
    rivals = (build_competitors({"market.competitors": real_firms}, our_price) if real_firms
             else synthesize_competitors(our_price, n_competitors))
    firms = [ours] + rivals
    prices = np.array([f.price0 for f in firms], dtype=float)
    weights = np.array([f.weight for f in firms], dtype=float)
    for _ in range(60):
        nxt = prices.copy()
        for k in range(len(firms)):
            br = best_response(k, prices, firms, cfg, reg)
            nxt[k] = prices[k] + cfg.step * (br - prices[k])
        dp = float(np.max(np.abs(nxt - prices)))
        prices = nxt
        if dp < cfg.eps_price:
            break
    shares = market_share(prices, weights, cfg.gamma)
    hhi = float(np.sum(shares ** 2))
    fragmented = hhi < 0.15
    return {
        "hhi": round(hhi, 4),
        "fragmented": fragmented,
        "our_share": round(float(shares[0]), 4),
        "n_players": len(firms),
        "note": ("рынок раздроблен (HHI < 0.15) — доминирование потребует вытеснения "
                 "многих мелких игроков, не победы над одним крупным" if fragmented else
                 "рынок концентрирован — один-два игрока уже держат заметную долю, "
                 "доминирование конкурентнее, но и выигрыш от вытеснения лидера весомее"),
    }


def path_to_dominance(*, geo: str = "UZ", periods: int = 16, threshold: float = DEFAULT_THRESHOLD,
                      price_grid: Tuple[float, ...] = DEFAULT_PRICE_GRID,
                      marketing_grid: Tuple[float, ...] = DEFAULT_MARKETING_GRID,
                      sample_size: int = 300, n_competitors: int = 3,
                      real_firms: Optional[List[Dict[str, Any]]] = None,
                      forecast: Optional[Dict[str, Any]] = None,
                      product_ref: Optional[str] = None,
                      base_price: Optional[float] = None,
                      base_price_source: Optional[str] = None,
                      seed: int = 0) -> Dict[str, Any]:
    """Путь к доле рынка: сетка ходов по своей цене → траектория доли по
    периодам для каждого → лучший рычаг (раньше всех пересекает порог, при
    равенстве — выше финальная доля). Один провалившийся рычаг (сбой
    симуляции) не гасит остальные — та же дисциплина изоляции, что у
    демонов платформы.

    ``real_firms`` (см. ``autoscan.py::real_competitor_firms``) — если
    заданы, игра идёт против РЕАЛЬНЫХ отслеживаемых/обнаруженных конкурентов,
    а не безымянных архетипов. ``forecast`` (см. ``iki.forecast.forecast_field``)
    — необязательный, отдельно поданный тренд СОБСТВЕННОГО роста клиента, для
    честного сопоставления с долей рынка (см. модульный docstring — оси не
    смешиваются). ``product_ref`` — реальный продукт клиента (см.
    ``server.py::/api/dominance``, резолвится из ``ClientProfileStore``); не
    задан — честный откат на заглушку "goods_normal" (см. ``_resolve_product``),
    результат несёт РЕАЛЬНО использованный ``product_ref`` (стеклянный ящик,
    не молчаливое допущение). ``base_price``/``base_price_source`` — РЕАЛЬНАЯ
    цена клиента и то, откуда она взята (см. ``resolve_base_price``,
    ``server.py::/api/dominance``); не заданы — честный откат на заглушку.
    ``marketing_grid`` — ВТОРОЙ, независимый рычаг (маркетинг/качество, см.
    ``DEFAULT_MARKETING_GRID``): своя сетка, своя ранжировка, НЕ смешивается с
    ценовой (та же дисциплина «раздельные оси», что у forecast/доли рынка)."""
    price = base_price if base_price is not None else _FALLBACK_BASE_PRICE
    price_source = base_price_source or "заглушка (цена не передана)"

    levers: List[LeverResult] = []
    for i, pc in enumerate(price_grid):
        try:
            traj, eq_type = _share_trajectory(pc, geo, periods, sample_size,
                                              real_firms, n_competitors, seed=seed + i,
                                              product_ref=product_ref, base_price=price)
        except Exception:
            continue   # один рычаг не смоделировался -- остальные всё равно считаем
        if not traj:
            continue
        levers.append(LeverResult(price_change=pc, trajectory=traj, final_share=traj[-1],
                                  periods_to_threshold=_periods_to_threshold(traj, threshold),
                                  eq_type=eq_type))

    if not levers:
        return {"error": "не удалось построить симуляцию (нет данных по географии/рынку)",
                "levers": [], "baseline": None, "best": None, "market_structure": None}

    baseline = next((l for l in levers if abs(l.price_change) < 1e-9), levers[len(levers) // 2])

    def _rank(l: LeverResult):
        return (l.periods_to_threshold if l.periods_to_threshold is not None else 10 ** 9,
                -l.final_share)
    best = min(levers, key=_rank)

    marketing_levers: List[MarketingLeverResult] = []
    for i, ms in enumerate(marketing_grid):
        try:
            traj, eq_type = _share_trajectory(0.0, geo, periods, sample_size,
                                              real_firms, n_competitors, seed=seed + 1000 + i,
                                              product_ref=product_ref, base_price=price,
                                              marketing_shift=ms)
        except Exception:
            continue
        if not traj:
            continue
        marketing_levers.append(MarketingLeverResult(
            a0_shift=ms, trajectory=traj, final_share=traj[-1],
            periods_to_threshold=_periods_to_threshold(traj, threshold), eq_type=eq_type))

    def _rank_marketing(l: MarketingLeverResult):
        return (l.periods_to_threshold if l.periods_to_threshold is not None else 10 ** 9,
                -l.final_share)
    best_marketing = min(marketing_levers, key=_rank_marketing) if marketing_levers else None

    market_structure = _market_structure_snapshot(real_firms, n_competitors)
    resolved_product, resolved_product_ref = _resolve_product(product_ref)

    if best.periods_to_threshold is not None:
        headline = (f"При ходе по цене {best.price_change * 100:+.0f}% доля пересекает порог "
                    f"{threshold * 100:.0f}% через {best.periods_to_threshold} период(ов) "
                    f"(равновесие «{best.eq_type}»).")
    else:
        headline = (f"Ни один из проверенных ходов по цене не выводит долю к "
                    f"{threshold * 100:.0f}% в горизонте {periods} периодов при текущей "
                    f"структуре рынка (лучший итог: {best.final_share * 100:.0f}% при ходе "
                    f"{best.price_change * 100:+.0f}%).")

    note = ("Доля рынка (равновесие Нэша/реактивная симуляция) и собственный рост выручки "
            "(iki.forecast) — РАЗНЫЕ оси: можно расти самому и при этом терять долю, если рынок "
            "растёт быстрее вас. Показаны раздельно, не смешаны в один индекс. "
            f"Базовая цена для симуляции: {round(price, 2)} ({price_source}).")
    if forecast and forecast.get("forecast"):
        f = forecast["forecast"]
        note += (f" Собственный тренд («{f.get('field', '?')}»): {f.get('trend', '?')} "
                 f"(уверенность {f.get('confidence', '?')}).")
    if best_marketing is not None:
        if best_marketing.periods_to_threshold is not None:
            note += (f" Второй рычаг (маркетинг/качество): сдвиг {best_marketing.a0_shift:+.2f} "
                     f"выводит долю к порогу через {best_marketing.periods_to_threshold} "
                     "период(ов) — сравните с ценовым рычагом выше, оси не смешаны.")
        else:
            note += (" Второй рычаг (маркетинг/качество): ни один из проверенных сдвигов "
                     "не выводит долю к порогу в этом горизонте.")

    return {
        "threshold": threshold, "periods": periods,
        "real_competitors": bool(real_firms),
        "product_ref": resolved_product_ref, "product_label": resolved_product.label,
        "geo": geo,
        "base_price": round(price, 2), "base_price_source": price_source,
        "baseline": baseline.to_dict(), "best": best.to_dict(),
        "levers": [l.to_dict() for l in levers],
        "marketing_levers": [l.to_dict() for l in marketing_levers],
        "best_marketing": best_marketing.to_dict() if best_marketing else None,
        "market_structure": market_structure,
        "headline": headline, "note": note,
    }


__all__ = ["path_to_dominance", "LeverResult", "MarketingLeverResult", "resolve_base_price",
          "DEFAULT_PRICE_GRID", "DEFAULT_MARKETING_GRID", "DEFAULT_THRESHOLD"]
