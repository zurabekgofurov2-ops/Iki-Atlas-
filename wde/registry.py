"""Реестр легальных публичных источников по географиям (модуль-справочник).

Только официальные/публичные источники с допускающими автоматический доступ
условиями (никаких коммерческих поисковых API — требование проекта). Ранг 1 —
первичный (ЦБ, госпорталы), >=2 — вторичные аналитические ленты.
"""

from __future__ import annotations

from typing import Dict, List

from .model import SourceSpec

#: центробанки поддерживаемых стран ЦА и соседей
_CENTRAL_BANK = {
    "UZ": ("cbu.uz", "Центральный банк Узбекистана"),
    "KZ": ("nationalbank.kz", "Нацбанк Казахстана"),
    "KG": ("nbkr.kg", "Нацбанк Кыргызстана"),
    "TJ": ("nbt.tj", "Нацбанк Таджикистана"),
    "AZ": ("cbar.az", "Центробанк Азербайджана"),
    "GE": ("nbg.gov.ge", "Нацбанк Грузии"),
}


def default_sources(geo: str) -> List[SourceSpec]:
    """Базовый набор источников для географии (ЦБ + аналитические ленты)."""
    geo = (geo or "UZ").upper()
    out: List[SourceSpec] = []
    cb = _CENTRAL_BANK.get(geo)
    if cb:
        domain, name = cb
        out.append(SourceSpec(key=domain, name=name, kind="portal",
                              category="central_bank",
                              url=f"https://{domain}/", rank=1, geo=geo))
        out.append(SourceSpec(key=f"{domain}#rss", name=f"{name} — лента",
                              kind="rss", category="analytics",
                              url=f"https://{domain}/rss", rank=2, geo=geo))
    return out
