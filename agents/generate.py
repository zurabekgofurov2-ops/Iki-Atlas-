"""Генератор гетерогенной экономики — люди (из движка) + фирмы/ДХ/фонды/техника/…

Люди берутся из реального ``population.generate_population`` (профили движка) и
оборачиваются сущностями. Прочие типы синтезируются детерминированно и связываются
типизированными рёбрами: домохозяйство СОДЕРЖИТ людей, фирма НАНИМАЕТ людей, фонд
ДЕРЖИТ фирмы, домохозяйство ВЛАДЕЕТ техникой. Так получается мини-экономика, по
которой распространяется решение политики.
"""

from __future__ import annotations

import random
from typing import Any, Dict, List

from .base import Entity


def generate_economy(geo: str, n_persons: int = 2000, seed: int = 3,
                     n_firms: int = 40, n_funds: int = 5,
                     n_assets: int = 60, n_products: int = 30,
                     n_orgs: int = 5) -> "List[Entity]":
    """Собрать смешанную популяцию сущностей со связями (детерминированно)."""
    from ..geo import get_geography
    from ..population.generator import generate_population

    g = get_geography(geo)
    profiles = generate_population(g, n_persons, seed)
    rng = random.Random(seed)

    persons: List[Entity] = []
    for i, pr in enumerate(profiles):
        # уникальный индекс в label → eid не коллизит у идентичных профилей (#12)
        persons.append(Entity("person", attrs=pr.to_dict(),
                              label=f"p{i}:{pr.profession},{pr.region}"))

    # домохозяйства: группируем людей по 1–4
    households: List[Entity] = []
    i = 0
    hh_idx = 0
    while i < len(persons):
        size = 1 + (hh_idx % 4)
        members = persons[i:i + size]
        income = sum(int(m.attrs.get("income", 0)) for m in members)
        hh = Entity("household", attrs={"income": income, "size": len(members)},
                    label=f"ДХ-{hh_idx}")
        hh.links = [("contains", m.eid) for m in members]
        households.append(hh)
        i += size
        hh_idx += 1

    # фирмы: гетерогенны по марже/рычагу/сектору; нанимают людей
    _SECTORS = ("розница", "производство", "услуги", "финансы", "агро")
    firms: List[Entity] = []
    for k in range(n_firms):
        margin = round(0.3 + 0.5 * rng.random(), 3)
        leverage = round(0.2 + 0.6 * rng.random(), 3)
        f = Entity("firm", attrs={"sector": _SECTORS[k % len(_SECTORS)],
                                  "margin": margin, "leverage": leverage,
                                  "size": rng.choice([10, 50, 200, 1000])},
                   label=f"Фирма-{k}")
        # нанимает нескольких людей
        emp = rng.sample(range(len(persons)), min(len(persons), rng.choice([3, 5, 8])))
        f.links = [("employs", persons[j].eid) for j in emp]
        firms.append(f)

    funds: List[Entity] = []
    for k in range(n_funds):
        fund = Entity("fund", attrs={"risk_appetite": round(0.3 + 0.5 * rng.random(), 3),
                                     "aum": rng.choice([1e6, 1e7, 1e8])},
                      label=f"Фонд-{k}")
        held = rng.sample(range(len(firms)), min(len(firms), 5))
        fund.links = [("holds", firms[j].eid) for j in held]
        funds.append(fund)

    assets: List[Entity] = []
    _ASSET = ("автомобиль", "станок", "трактор", "сервер", "погрузчик")
    for k in range(n_assets):
        a = Entity("asset", attrs={"asset_type": _ASSET[k % len(_ASSET)],
                                   "financed": rng.random() < 0.6,
                                   "utilization": round(0.4 + 0.5 * rng.random(), 3)},
                   label=f"{_ASSET[k % len(_ASSET)]}-{k}")
        if households:
            owner = households[rng.randrange(len(households))]
            owner.links.append(("owns", a.eid))
        assets.append(a)

    products: List[Entity] = []
    for k in range(n_products):
        products.append(Entity("product",
                               attrs={"elasticity": round(0.5 + 1.5 * rng.random(), 3),
                                      "price_level": rng.choice([1e5, 1e6, 5e6])},
                               label=f"SKU-{k}"))

    orgs: List[Entity] = []
    for k in range(n_orgs):
        orgs.append(Entity("organization", attrs={"public": k % 2 == 0},
                          label=f"Орг-{k}"))

    return persons + households + firms + funds + assets + products + orgs


__all__ = ["generate_economy"]
