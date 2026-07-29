"""Автопилот — «запрос + согласие → система вводит всё остальное сама».

Клиент делает ДВА действия: вводит запрос словами и соглашается на использование
внутренних данных. Дальше система сама: разбирает запрос (продукт, гео, ход),
САМА открывает структуру рынка (число конкурентов — не клиент вводит), гоняет
причинно-каскадный «Мозг» и реактивную динамику, и выдаёт НЕОЧЕВИДНЫЙ разбор
(механизм, условия успеха, реакция рынка, риски), а не тавтологию.

За флагом ``IKI_BRAIN`` (нужен рассуждающий слой). Без согласия — приём/обработка
внутренних данных не выполняется. Тяжёлый путь (популяция+симуляция) инъектируется
как ``runner`` для тестов.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from .intake.a1_parse import parse_query
from .intake.market_structure import discover_market_structure
from .intake.resolver import resolve_scenario
from .brain.insight import build_insight


#: ключевые слова целевой географии (расширяемо)
_GEO_HINTS = {
    "US": ("сша", "usa", " us ", "америк", "штат", "united states"),
    "RU": ("росси", "russia", " рф "),
    "KZ": ("казахстан", "kazakhstan"),
    "UZ": ("узбекистан", "uzbekistan", "ташкент"),
}


def _detect_geo(query: str) -> Optional[str]:
    q = f" {query.lower()} "
    for code, hints in _GEO_HINTS.items():
        if any(h in q for h in hints):
            return code
    return None


def answer(query: str, consent: bool, geo: Optional[str] = None,
           sample_size: int = 3000, runner: Optional[Callable] = None
           ) -> Dict[str, Any]:
    """Ответить на запрос в режиме автопилота (всё, кроме запроса/согласия, — само)."""
    if not consent:
        return {"ok": False,
                "need": "consent",
                "message": ("нужно согласие на использование внутренних данных — "
                            "без него система не обрабатывает данные клиента")}

    parsed = parse_query(query)
    product = getattr(parsed, "product_hint", None) or "consumer_credit"
    target_geo = (geo or _detect_geo(query)
                  or getattr(parsed, "geo_hint", None) or "UZ")

    # Claude-резолвер: свободная стратегия → рычаги, которые движок реально умеет
    spec = resolve_scenario(query, geo=target_geo, product=product)
    target_geo, product = spec.geo, spec.product
    # АБСОЛЮТНЫЕ уровни рутов (baseline+дельта): пайплайн потребляет руты как уровни,
    # иначе знак монетарных/доверительных рычагов инвертируется (см. code-review #1)
    roots = spec.absolute_roots()
    price_change = roots.get("price_change", 0.0)

    structure = discover_market_structure(product, target_geo)

    auto_params = {
        "geo": target_geo, "product": product,
        "decision_type": spec.decision_type,
        "levers": roots,                                    # рычаги от резолвера
        "price_change": price_change,
        "n_competitors": structure["n_competitors"],       # НАЙДЕНО системой
        "market_concentration": structure["concentration"],
        "market_structure_source": structure["source"],
        "resolver_source": spec.source,
        "assumptions": spec.assumptions,                   # как система поняла запрос
        "unmodeled": spec.unmodeled,                       # что честно НЕ смоделировано
        "confidence": spec.confidence,
        "clarifying_question": spec.clarifying_question,
    }

    run = runner or _default_run
    ran = run(product=product, geo=target_geo, price_change=price_change,
              roots=roots, n_competitors=structure["n_competitors"],
              sample_size=sample_size, query=query)
    if not ran.get("ok"):
        return {"ok": False, "auto_params": auto_params,
                "boundary": ran.get("boundary"),
                "message": ran.get("message", "не удалось выполнить прогон")}

    insight = build_insight(ran.get("brain", {}), ran.get("dynamics"))
    return {
        "ok": True,
        "query": query,
        "consent": True,
        "auto_params": auto_params,          # всё введено системой автоматически
        "forecast": ran.get("forecast"),
        "insight": insight,
        "note": "клиент задал только запрос и согласие; остальное система вывела сама",
    }


def _default_run(product: str, geo: str, price_change: float,
                 n_competitors: int, sample_size: int, query: str,
                 roots: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """Реальный прогон: популяция + «Мозг» + реактив (с авто-конкурентами)."""
    try:
        from .geo import get_geography
        from .population.generator import generate_population
        from .engine.products import get_product
        from .models import Scenario
        from .brain import build_brain_report
    except Exception as e:                      # pragma: no cover
        return {"ok": False, "message": f"импорт: {e}"}

    try:
        g = get_geography(geo)
    except Exception:
        return {"ok": False,
                "boundary": f"нет популяционных данных для '{geo}'",
                "message": (f"география '{geo}' пока без модели населения — "
                            f"структура рынка выведена, но полная симуляция спроса "
                            f"требует данных по '{geo}' (честная граница)")}

    irm = {r: info[1] for r, info in g.regions.items()}
    agents = generate_population(g, sample_size, 3)
    try:
        prod = get_product(product)
    except Exception:
        prod = get_product("consumer_credit")
    scen = Scenario(product=prod.family, product_ref=product,
                    price_change=price_change, payment=1300000, price=6000000)
    root_values = {"price_change": price_change}
    if roots:
        root_values.update(roots)               # рычаги резолвера (ставка/доверие/…)
    brain = build_brain_report(agents, scen, prod, irm, roots=root_values,
                               geo=geo, product_ref=product)

    dynamics = None
    try:
        from .engine.social import build_graph
        from .engine.market_models import MarketConfig
        from .engine.reactive import (simulate_reactive, firms_from_intake,
                                       project_to_dynamics_dict)
        cfg = MarketConfig()
        numeric = {"market.n_competitors": n_competitors}
        state, firms, reg = firms_from_intake(numeric, None, prod, scen, cfg, True)
        sg = build_graph(agents, 0)
        eq = simulate_reactive(agents, scen, prod, state, firms, reg, cfg, irm, sg,
                               periods=8, seed=0)
        dynamics = project_to_dynamics_dict(eq)
    except Exception:
        dynamics = None

    u = brain.get("unified", {})
    return {"ok": True,
            "forecast": u.get("forecast_integrated", u.get("forecast_engine")),
            "brain": brain, "dynamics": dynamics}


__all__ = ["answer"]
