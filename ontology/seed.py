"""Демонстрационная онтология по диаграмме — типы, связи, действия, инстансы.

Воспроизводит дух картинки: объекты (``Asset`` #731 с Health Score, ``CreditMarket``
как симулируемый объект-рынок, ``Portfolio``), типизированные связи (``Contains``,
``DependsOn``, ``Delivers``) и действия (``UpdateForecast``, ``RaiseRate``,
``OptimizePortfolio``). Детерминированно; строит наполненную онтологию из данного
рантайма.
"""

from __future__ import annotations

from .schema import ObjectType, LinkType, ActionType, PropertySpec as P
from .kinetic import Ontology


# ==========================================================================
# Типы
# ==========================================================================
def object_types():
    return [
        ObjectType("Asset", "Актив", primary_key="pk", properties=(
            P("pk", "string", required=True),
            P("name", "string", is_title=True),
            P("engineer", "string"), P("region", "string"),
            P("location", "string"), P("health_score", "number"))),
        ObjectType("CreditMarket", "Кредитный рынок", primary_key="pk", properties=(
            P("pk", "string", required=True),
            P("name", "string", is_title=True),
            P("geo", "geo"), P("product_ref", "string"),
            P("price_change", "number"), P("inflation", "number"),
            P("policy_rate", "number"), P("competitor_rel", "number"),
            P("sentiment", "number"), P("trust", "number"),
            # выходы симуляции (write-back)
            P("forecast_yes_rate", "number"), P("health_score", "number"),
            P("consensus", "number"))),
        ObjectType("Portfolio", "Портфель", primary_key="pk", properties=(
            P("pk", "string", required=True),
            P("name", "string", is_title=True),
            P("chosen_option", "string"), P("expected_forecast", "number"))),
    ]


def link_types():
    return [
        LinkType("Contains", "содержит", "Portfolio", "CreditMarket"),
        LinkType("DependsOn", "зависит от", "CreditMarket", "Asset"),
        LinkType("Delivers", "обслуживает", "Asset", "CreditMarket"),
    ]


def action_types():
    return [
        ActionType("UpdateForecast", "Update Forecast", "CreditMarket",
                   effect_ref="update_forecast", triggers_sim=True,
                   writes=("forecast_yes_rate", "health_score", "consensus")),
        ActionType("RaiseRate", "Поднять ставку", "CreditMarket",
                   effect_ref="raise_rate",
                   params=(P("delta", "number", required=True),),
                   writes=("policy_rate", "price_change")),
        ActionType("OptimizePortfolio", "Optimize Portfolio", "Portfolio",
                   effect_ref="optimize_portfolio", triggers_sim=True,
                   writes=("chosen_option", "expected_forecast")),
    ]


def register_types(onto: Ontology) -> Ontology:
    for t in object_types():
        onto.register_object_type(t)
    for t in link_types():
        onto.register_link_type(t)
    for t in action_types():
        onto.register_action_type(t)
    return onto


# ==========================================================================
# Инстансы (наполнение)
# ==========================================================================
def seed_instances(onto: Ontology):
    """Создать объекты и связи; вернуть словарь ключевых объектов."""
    asset = onto.create_object("Asset", "731", {
        "name": "Asset #731", "engineer": "J. Simmons", "region": "JP 14",
        "location": "39.4142700", "health_score": 90})
    mkt_uz = onto.create_object("CreditMarket", "uz-consumer", {
        "name": "UZ · потребкредит", "geo": "UZ", "product_ref": "consumer_credit",
        "price_change": 0.0, "inflation": 0.12, "policy_rate": 0.10,
        "competitor_rel": 1.1, "sentiment": 0.1, "trust": 0.5})
    mkt_uz2 = onto.create_object("CreditMarket", "uz-auto", {
        "name": "UZ · автокредит", "geo": "UZ", "product_ref": "consumer_credit",
        "price_change": 0.0, "inflation": 0.12, "policy_rate": 0.10,
        "competitor_rel": 1.0, "sentiment": 0.0, "trust": 0.55})
    portfolio = onto.create_object("Portfolio", "uz-book", {"name": "UZ кредитный портфель"})
    onto.link("Contains", portfolio, mkt_uz)
    onto.link("Contains", portfolio, mkt_uz2)
    onto.link("Delivers", asset, mkt_uz)
    return {"asset": asset, "market": mkt_uz, "market2": mkt_uz2,
            "portfolio": portfolio}


def build_seed_ontology(store=None, simulator=None) -> Ontology:
    """Полная демо-онтология: типы + инстансы (симулятор опционален)."""
    onto = Ontology(store=store, simulator=simulator)
    register_types(onto)
    seed_instances(onto)
    return onto


__all__ = ["object_types", "link_types", "action_types", "register_types",
           "seed_instances", "build_seed_ontology"]
