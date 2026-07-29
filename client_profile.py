"""Профиль клиента — настройка развёртывания Атласа под конкретного заказчика.

Зачем. Атлас разворачивается по одному экземпляру на клиента (см. README форка
и DEPLOY.md — не многоарендный SaaS-сервер на много клиентов сразу). При
внедрении интеграционная команда должна настроить ЭТОТ конкретный экземпляр:
бизнес-категория клиента (какая из 10 надгрупп таксономии Атласа ему ближе),
какие продукты движка ему реально нужны (банку — кредит/депозит, заводу —
товарная цена, никому не нужны сразу все 9), и какие новостные источники
кормят его ленту событий (см. worldnews.py -- DEFAULT_SOURCES общие, у
конкретного клиента может быть своя отраслевая пресса).

Хранилище — ОДНА запись на развёртывание (не реестр), append-only NDJSON —
тот же стиль, что остальные сторы платформы: обновление = новая запись,
последняя по журналу побеждает.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config


@dataclass
class ClientProfile:
    business_category: str = ""          # ключ надгруппы atlas_taxonomy_10x10.json, или "" (не задано)
    industry_code: str = ""               # код iki.industry_classification (ISIC-based, детальнее надгруппы), или ""
    enabled_products: List[str] = field(default_factory=list)   # [] = все продукты каталога доступны
    news_sources: List[Dict[str, Any]] = field(default_factory=list)  # [] = worldnews.DEFAULT_SOURCES
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {"business_category": self.business_category,
                "industry_code": self.industry_code,
                "enabled_products": list(self.enabled_products),
                "news_sources": list(self.news_sources),
                "updated_at": self.updated_at}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ClientProfile":
        return cls(business_category=d.get("business_category", ""),
                   industry_code=d.get("industry_code", ""),
                   enabled_products=list(d.get("enabled_products", [])),
                   news_sources=list(d.get("news_sources", [])),
                   updated_at=d.get("updated_at", 0.0))


class ClientProfileStore:
    """Append-only NDJSON, одна актуальная запись (последняя по журналу)."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else (config.data_dir() / "client_profile")
        self._path = self.root / "profile.ndjson"
        self._current = ClientProfile()
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        with self._path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                self._current = ClientProfile.from_dict(d)

    def get(self) -> ClientProfile:
        return self._current

    def update(self, business_category: Optional[str] = None,
              industry_code: Optional[str] = None,
              enabled_products: Optional[List[str]] = None,
              news_sources: Optional[List[Dict[str, Any]]] = None,
              now: Optional[float] = None) -> ClientProfile:
        cur = self._current
        p = ClientProfile(
            business_category=(business_category if business_category is not None
                               else cur.business_category),
            industry_code=(industry_code if industry_code is not None
                          else cur.industry_code),
            enabled_products=(list(enabled_products) if enabled_products is not None
                              else list(cur.enabled_products)),
            news_sources=(list(news_sources) if news_sources is not None
                         else list(cur.news_sources)),
            updated_at=now if now is not None else time.time())
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(p.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")
        self._current = p
        return p


def business_categories() -> List[Dict[str, str]]:
    """10 надгрупп бизнес-таксономии Атласа -- то же, что atlas_taxonomy.py читает
    для механизмов, здесь просто список для выбора в профиле клиента."""
    here = Path(__file__).resolve().parent
    fp = here / ".." / "data" / "atlas_domains_catalog" / "atlas_taxonomy_10x10.json"
    try:
        with open(fp, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    return [{"key": s["key"], "label": s["label"]} for s in data.get("supergroups", [])]


def resolve_news_sources(profile: ClientProfile):
    """Профиль задал свои ленты -> использовать их (как NewsSource); иначе --
    общий DEFAULT_SOURCES. Отдельная функция, не метод ClientProfile, чтобы
    не тянуть worldnews.py в этот модуль без необходимости (клиентский профиль
    не должен требовать всего движка, чтобы просто прочитать/записать себя)."""
    from .worldnews import DEFAULT_SOURCES, NewsSource
    if not profile.news_sources:
        return DEFAULT_SOURCES
    out = []
    for s in profile.news_sources:
        out.append(NewsSource(key=s["key"], name=s.get("name", s["key"]),
                              url=s["url"], category=s.get("category", "international"),
                              topic_filter=s.get("topic_filter", True)))
    return out


__all__ = ["ClientProfile", "ClientProfileStore", "business_categories", "resolve_news_sources"]
