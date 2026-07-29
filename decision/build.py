"""Сборка полноценного объекта Decision (Фаза 4, продуктовый слой).

Decision становится первичной сущностью продукта: не «отчёт», а решение с
опциями, прогнозом по каждой, ранжированной рекомендацией и планом мониторинга
последствий. Report — одно из его представлений.

* ``build_options`` — базовое решение + альтернативы («мягче»/«жёстче») для
  сравнения;
* ``build_forecasts`` — прогноз доли «да» по каждой опции (один ``yes_rates_many``,
  без квадратичности) + честный интервал;
* ``rank_and_recommend`` — ранжирование и рекомендация с отрывом лидера;
* ``build_monitoring`` — триггеры пересчёта, выведенные из текущего макрорежима.

Всё детерминированно, без LLM.
"""

from __future__ import annotations

from dataclasses import replace as _dc_replace
from typing import Any, Dict, List, Optional

from ..engine.engine import yes_rates_many
from .model import (MonitoringPlan, MonitoringTrigger, Option, OutcomeForecast,
                    Recommendation, scenario_hash)

#: множители хода решения для альтернативных опций
_OPTION_VARIANTS = [("base", "Базовое решение", 1.0),
                    ("softer", "Мягче (половина хода)", 0.5),
                    ("harder", "Жёстче (полтора хода)", 1.5)]


def build_options(base_scenario, decision_text: str, geo: str,
                  product_ref: str) -> List[Option]:
    """Базовое решение + альтернативы (мягче/жёстче) как сравнимые опции."""
    dp = float(getattr(base_scenario, "price_change", 0.0) or 0.0)
    out: List[Option] = []
    for key, label, mult in _OPTION_VARIANTS:
        if key != "base" and dp == 0.0:
            continue                       # без ценового хода варианты не нужны
        sh = scenario_hash(geo, product_ref, decision_text,
                           {"price_change": dp * mult})
        out.append(Option(key=key, label=label, scenario_ref=sh,
                          description=f"изменение ×{mult:g}"))
    return out


def build_forecasts(agents, base_scenario, product, income_ref_map,
                    options: List[Option], half_width: float = 0.0,
                    static_by_key: Optional[Dict[str, float]] = None
                    ) -> List[OutcomeForecast]:
    """Прогноз доли «да» по каждой опции (один векторный проход на все опции)."""
    dp = float(getattr(base_scenario, "price_change", 0.0) or 0.0)
    mult = {k: m for k, _, m in _OPTION_VARIANTS}
    scenarios = [_dc_replace(base_scenario, price_change=dp * mult.get(o.key, 1.0))
                 for o in options]
    rates = yes_rates_many(agents, scenarios, product, income_ref_map)
    out: List[OutcomeForecast] = []
    for o, yr in zip(options, rates):
        st = (static_by_key or {}).get(o.key, yr)
        out.append(OutcomeForecast(
            option_key=o.key, yes_rate=round(yr, 4),
            interval_low=round(max(0.0, yr - half_width), 4),
            interval_high=round(min(1.0, yr + half_width), 4),
            equilibrium_yes_rate=round(yr, 4), static_yes_rate=round(st, 4),
            note="прогноз доли принятия по опции"))
    return out


def rank_and_recommend(options: List[Option], forecasts: List[OutcomeForecast],
                       avg_confidence: float = 0.0) -> Recommendation:
    """Ранжировать опции по принимаемости и дать рекомендацию с отрывом лидера."""
    by_key = {f.option_key: f for f in forecasts}
    ranked = sorted(options, key=lambda o: by_key.get(o.key,
                    OutcomeForecast(o.key, 0.0)).yes_rate, reverse=True)
    ranking = [o.key for o in ranked]
    if not ranked:
        return Recommendation()
    top = by_key.get(ranked[0].key) or OutcomeForecast(ranked[0].key, 0.0)
    second = (by_key.get(ranked[1].key) or OutcomeForecast(ranked[1].key, 0.0)
              if len(ranked) > 1 else None)
    separation = round((top.yes_rate - second.yes_rate), 4) if second else 0.0
    note = (f"Наиболее принимаемая опция: «{ranked[0].label}» "
            f"({top.yes_rate:.0%} «да»). Бизнес-цель может отличаться от "
            f"максимума принятия — сравните с интервалами.")
    return Recommendation(chosen_option=ranked[0].key,
                          confidence=round(avg_confidence, 3), ranking=ranking,
                          separation=separation, note=note)


def build_monitoring(machine_numeric: Dict[str, float], regime_shifted: bool = False,
                     horizon_periods: int = 4) -> MonitoringPlan:
    """Триггеры пересчёта из текущего макрорежима: что должно измениться, чтобы
    прогноз устарел."""
    numeric = machine_numeric or {}
    triggers: List[MonitoringTrigger] = []
    infl = numeric.get("central_bank.inflation_rate")
    if infl is not None:
        triggers.append(MonitoringTrigger(
            metric="central_bank.inflation_rate",
            threshold=round(float(infl) + 0.03, 4), direction="above",
            baseline=round(float(infl), 4),
            note="инфляция выросла существенно выше учтённой"))
    rate = numeric.get("central_bank.policy_rate")
    if rate is not None:
        triggers.append(MonitoringTrigger(
            metric="central_bank.policy_rate",
            threshold=round(float(rate) + 0.02, 4), direction="above",
            baseline=round(float(rate), 4),
            note="ставка ЦБ поднялась выше учтённой"))
    comp = numeric.get("market.competitor_rate_rel")
    if comp is not None:
        triggers.append(MonitoringTrigger(
            metric="market.competitor_rate_rel",
            threshold=round(float(comp) - 0.05, 4), direction="below",
            baseline=round(float(comp), 4),
            note="конкурент заметно снизил ставку"))
    return MonitoringPlan(triggers=triggers, horizon_periods=horizon_periods)
