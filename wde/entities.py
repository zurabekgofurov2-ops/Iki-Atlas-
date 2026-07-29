"""Entity Resolver (модуль 10) — канонизация и слияние сущностей.

Разные написания одной организации/продукта («ЦБ РУз», «Центральный банк
Узбекистана», «cbu.uz») сводятся к одной сущности с каноническим именем и
набором алиасов. Детерминированно: id — контент-хэш канонической формы,
слияние по нормализованному имени; порядок алиасов стабилен (сортировка).
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Tuple

from .model import Entity, content_hash

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[«»\"'`.,()]+")


def canonical_name(name: str) -> str:
    """Нормализованная форма имени для сопоставления (детерминированно)."""
    s = (name or "").lower().strip()
    s = _PUNCT.sub(" ", s)
    s = _WS.sub(" ", s).strip()
    return s


class EntityResolver:
    """Слияние упоминаний в канонические сущности."""

    def resolve(self, mentions: Iterable[Tuple[str, str, Dict[str, Any]]]
                ) -> List[Entity]:
        """mentions: (имя, тип, атрибуты) → список уникальных сущностей."""
        by_key: Dict[str, Entity] = {}
        for name, etype, attrs in mentions:
            canon = canonical_name(name)
            if not canon:
                continue
            key = canon + "|" + (etype or "")
            ent = by_key.get(key)
            if ent is None:
                ent = Entity(id="e_" + content_hash(key)[:16], name=name.strip(),
                             etype=etype or "", aliases=[], attributes=dict(attrs or {}))
                by_key[key] = ent
            else:
                if name.strip() != ent.name and name.strip() not in ent.aliases:
                    ent.aliases.append(name.strip())
                ent.attributes.update(attrs or {})
        out = list(by_key.values())
        for e in out:
            e.aliases = sorted(set(e.aliases))     # детерминированный порядок
        out.sort(key=lambda e: e.id)
        return out
