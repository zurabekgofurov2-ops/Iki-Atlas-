"""Поведение по видам сущностей — реакция на сценарий.

«Человек» ДЕЛЕГИРУЕТ в верифицированный движок (та же формула полезности). Прочие
виды несут first-cut поведенческие приоры (уровень candidate): простые, честные,
прозрачные правила на канонических рутах (ставка/инфляция/цена), калибруемые позже
исходами. Все детерминированы.
"""

from __future__ import annotations

from typing import Any, Dict

from ..engine.calibration import _INFLATION_ANCHOR, _RATE_ANCHOR
from .base import Entity, EntityResponse, register_behavior, _clamp01


def _roots(ctx: Dict[str, Any]) -> Dict[str, float]:
    return ctx.get("roots", {})


def _rate_dev(ctx) -> float:
    return _roots(ctx).get("central_bank.policy_rate", _RATE_ANCHOR) - _RATE_ANCHOR


def _infl_dev(ctx) -> float:
    return _roots(ctx).get("central_bank.inflation_rate", _INFLATION_ANCHOR) - _INFLATION_ANCHOR


def _price_change(ctx) -> float:
    return _roots(ctx).get("price_change", 0.0)


# ==========================================================================
# Человек — делегирование в движок (не игрушка)
# ==========================================================================
def person_behavior(e: Entity, ctx: Dict[str, Any]) -> EntityResponse:
    from ..engine.engine import decide
    agent = dict(e.attrs)
    agent.setdefault("adults", 2 if agent.get("married") else 1)
    scen = ctx.get("scen") or {}
    p = ctx.get("product") or {}
    d = decide(agent, scen, p)
    decision = int(d.get("decision", 0))
    conf = float(d.get("confidence", 0.5))
    prop = conf if decision == 1 else 1.0 - conf
    # сигнал занятости от связанной фирмы (кросс-тип: фирма ужимается → спрос ниже)
    emp = float(ctx.get("employment_signal", {}).get(e.eid, 0.0))
    prop = _clamp01(prop + 0.3 * emp)
    return EntityResponse(e.eid, "person", round(prop, 6), prop >= 0.5,
                          {"engine_decision": decision, "employment": emp})


# ==========================================================================
# Фирма — инвестиции/экспансия по марже, рычагу и стоимости капитала
# ==========================================================================
def firm_behavior(e: Entity, ctx: Dict[str, Any]) -> EntityResponse:
    margin = float(e.attrs.get("margin", 0.5))
    leverage = float(e.attrs.get("leverage", 0.5))
    prop = (0.5 + 0.4 * (margin - 0.5) - 1.5 * leverage * _rate_dev(ctx)
            - 0.5 * _price_change(ctx) - 0.3 * _infl_dev(ctx))
    prop = _clamp01(prop)
    return EntityResponse(e.eid, "firm", round(prop, 6), prop >= 0.5,
                          {"margin": margin, "rate_dev": round(_rate_dev(ctx), 4)},
                          emits={"employment": round(prop - 0.5, 6)})


# ==========================================================================
# Домохозяйство — агрегат связанных людей под бюджетным ограничением
# ==========================================================================
def household_behavior(e: Entity, ctx: Dict[str, Any]) -> EntityResponse:
    member_prop = ctx.get("member_prop", {})
    members = [t for (rel, t) in e.links if rel == "contains"]
    vals = [member_prop[t] for t in members if t in member_prop]
    if vals:
        base = sum(vals) / len(vals)
    else:
        base = _clamp01(0.5 - 1.0 * _rate_dev(ctx))
    income = float(e.attrs.get("income", 0.0))
    payment = float((ctx.get("roots") or {}).get("payment", 0.0)) \
        or float(ctx.get("payment", 0.0))
    budget_gate = 1.0
    if income > 0 and payment > 0:
        dti = payment / income
        budget_gate = _clamp01(1.2 - 2.0 * dti)   # высокая долговая нагрузка душит
    prop = _clamp01(base * budget_gate)
    return EntityResponse(e.eid, "household", round(prop, 6), prop >= 0.5,
                          {"members": float(len(vals)), "budget_gate": round(budget_gate, 3)})


# ==========================================================================
# Фонд — аллокация: рост ставки → уход из кредитного риска
# ==========================================================================
def fund_behavior(e: Entity, ctx: Dict[str, Any]) -> EntityResponse:
    appetite = float(e.attrs.get("risk_appetite", 0.5))
    prop = _clamp01(0.5 + 0.3 * (appetite - 0.5) - 1.0 * _rate_dev(ctx))
    return EntityResponse(e.eid, "fund", round(prop, 6), prop >= 0.5,
                          {"risk_appetite": appetite})


# ==========================================================================
# Организация (гос/НКО) — чувствительна к политике/инфляции
# ==========================================================================
def organization_behavior(e: Entity, ctx: Dict[str, Any]) -> EntityResponse:
    prop = _clamp01(0.5 - 0.5 * _rate_dev(ctx) + 0.2 * _infl_dev(ctx))
    return EntityResponse(e.eid, "organization", round(prop, 6), prop >= 0.5,
                          {"rate_dev": round(_rate_dev(ctx), 4)})


# ==========================================================================
# Техника/оборудование — финансируемая покупка, чувствительна к ставке/цене
# ==========================================================================
def asset_behavior(e: Entity, ctx: Dict[str, Any]) -> EntityResponse:
    financed = bool(e.attrs.get("financed", True))
    util = float(e.attrs.get("utilization", 0.7))
    rate_pen = 1.5 * _rate_dev(ctx) if financed else 0.3 * _rate_dev(ctx)
    prop = _clamp01(0.4 + 0.3 * util - rate_pen - 0.6 * _price_change(ctx))
    return EntityResponse(e.eid, "asset", round(prop, 6), prop >= 0.5,
                          {"financed": float(financed), "utilization": util})


# ==========================================================================
# Продукт (SKU) — спрос по ценовой эластичности
# ==========================================================================
def product_behavior(e: Entity, ctx: Dict[str, Any]) -> EntityResponse:
    elasticity = float(e.attrs.get("elasticity", 1.0))
    prop = _clamp01(0.5 - elasticity * _price_change(ctx) - 0.2 * _infl_dev(ctx))
    return EntityResponse(e.eid, "product", round(prop, 6), prop >= 0.5,
                          {"elasticity": elasticity})


def register_all() -> None:
    register_behavior("person", person_behavior)
    register_behavior("firm", firm_behavior)
    register_behavior("household", household_behavior)
    register_behavior("fund", fund_behavior)
    register_behavior("organization", organization_behavior)
    register_behavior("asset", asset_behavior)
    register_behavior("product", product_behavior)


register_all()

__all__ = ["register_all", "person_behavior", "firm_behavior",
           "household_behavior", "fund_behavior", "organization_behavior",
           "asset_behavior", "product_behavior"]
