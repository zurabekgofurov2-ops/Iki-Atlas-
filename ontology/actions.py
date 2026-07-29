"""Эффект-функции действий — кинетика онтологии (write-back + запуск симуляции).

Каждый эффект: ``fn(instance, params, ctx) -> (new_props, sim_meta)``.
``ctx.simulate(roots, meta)`` — инъецируемый симулятор (по умолчанию — движок+каскад
«Мозга», см. :mod:`iki.ontology.simulate`); ``ctx.ontology`` — рантайм для обхода
связей (портфель → рынки). Детерминированно: эффект — чистая функция от состояния,
параметров и результата симулятора.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

#: свойства объекта-рынка → канонические руты движка/каскада
_PROP_TO_ROOT = {
    "price_change": "price_change",
    "inflation": "central_bank.inflation_rate",
    "policy_rate": "central_bank.policy_rate",
    "competitor_rel": "market.competitor_rate_rel",
    "sentiment": "media.sentiment",
    "trust": "market.trust",
}


def roots_from_props(props: Dict[str, Any]) -> Dict[str, float]:
    """Собрать руты сценария из свойств объекта-рынка."""
    roots: Dict[str, float] = {}
    for prop, root in _PROP_TO_ROOT.items():
        if props.get(prop) is not None:
            roots[root] = float(props[prop])
    return roots


# ==========================================================================
# Эффекты
# ==========================================================================
def raise_rate(instance, params: Dict[str, Any], ctx) -> Tuple[Dict[str, Any], Dict]:
    """Решение «поднять ставку»: пишет обратно policy_rate и price_change (+delta)."""
    delta = float(params.get("delta", 0.0))
    p = dict(instance.props)
    p["policy_rate"] = float(p.get("policy_rate", 0.0)) + delta
    p["price_change"] = float(p.get("price_change", 0.0)) + delta
    return p, {"decision": "raise_rate", "delta": delta}


def _forecast_of(res: Dict[str, Any]) -> float:
    """Прогноз из результата симулятора, устойчиво к None (ключ есть, значение None
    при пустой/вырожденной популяции — .get с дефолтом сюда не спасает). code-review #6."""
    v = res.get("forecast_integrated")
    if v is None:
        v = res.get("forecast_engine")
    return float(v) if v is not None else 0.0


def update_forecast(instance, params: Dict[str, Any], ctx) -> Tuple[Dict[str, Any], Dict]:
    """Действие «Update Forecast»: запускает каскад-симуляцию и пишет прогноз в объект."""
    roots = roots_from_props(instance.props)
    meta = {"geo": instance.props.get("geo", ""),
            "product_ref": instance.props.get("product_ref", "")}
    res = ctx.simulate(roots, meta)
    fc = _forecast_of(res)
    p = dict(instance.props)
    p["forecast_yes_rate"] = round(fc, 6)
    p["health_score"] = round(fc * 100)          # как Asset #731 (Health Score 90)
    if res.get("consensus") is not None:
        p["consensus"] = res["consensus"]
    return p, res


def optimize_portfolio(instance, params: Dict[str, Any], ctx) -> Tuple[Dict[str, Any], Dict]:
    """Действие «Optimize Portfolio»: сравнить опции по связанным рынкам, выбрать лучшую.

    Опции = кандидатные сдвиги ставки (Option 01/02/03). Для каждой опции каждый
    связанный рынок пересимулируется; портфельный прогноз = среднее. Пишет выбранную
    опцию и ожидаемый прогноз в объект-портфель.
    """
    options = params.get("options") or [
        {"label": "Option 01 · hold", "delta": 0.0},
        {"label": "Option 02 · +2pp", "delta": 0.02},
        {"label": "Option 03 · -2pp", "delta": -0.02},
    ]
    children = ctx.linked_markets(instance.oid)
    scored = []
    for opt in options:
        d = float(opt.get("delta", 0.0))
        fcs = []
        for child in children:
            roots = roots_from_props(child.props)
            roots["central_bank.policy_rate"] = roots.get(
                "central_bank.policy_rate", 0.0) + d
            roots["price_change"] = roots.get("price_change", 0.0) + d
            r = ctx.simulate(roots, {"geo": child.props.get("geo", ""),
                                     "product_ref": child.props.get("product_ref", "")})
            fcs.append(_forecast_of(r))
        score = round(sum(fcs) / len(fcs), 6) if fcs else 0.0
        scored.append({"label": opt.get("label", ""), "delta": d,
                       "expected_forecast": score, "n_markets": len(fcs)})
    scored.sort(key=lambda s: (-s["expected_forecast"], s["delta"]))
    best = scored[0] if scored else {"label": "", "expected_forecast": 0.0}
    p = dict(instance.props)
    p["chosen_option"] = best["label"]
    p["expected_forecast"] = best["expected_forecast"]
    return p, {"options": scored, "chosen": best}


#: реестр эффектов по имени (ActionType.effect_ref → функция)
EFFECTS: Dict[str, Callable] = {
    "raise_rate": raise_rate,
    "update_forecast": update_forecast,
    "optimize_portfolio": optimize_portfolio,
}


__all__ = ["EFFECTS", "roots_from_props", "raise_rate", "update_forecast",
           "optimize_portfolio"]
