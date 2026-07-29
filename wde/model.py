"""Модель данных World Data Engine (иммутабельные, контент-адресуемые записи).

Все идентификаторы — детерминированные контент-хэши (md5 канонизированного
содержимого), без времени: одинаковый вход всегда даёт один id (инвариант 3
«сырьё иммутабельно» + детерминизм). Время хранится отдельным полем для аудита,
но в id не входит.

Поток типов: ``RawRecord`` (сырьё как есть) → ``NormalizedRecord`` (машинный
вид) → ``Fact`` / ``Entity`` → ``WorldState`` (версионированный слепок среды).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple


def content_hash(*parts: Any) -> str:
    """Детерминированный md5 канонизированного содержимого (без времени)."""
    blob = json.dumps(list(parts), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)
    return hashlib.md5(blob.encode("utf-8")).hexdigest()


# ==========================================================================
# Источник и результат сбора
# ==========================================================================
@dataclass(frozen=True)
class SourceSpec:
    """Описание легального публичного источника (реестр коннекторов)."""

    key: str                     # стабильный ключ источника ("cbu.uz")
    name: str
    kind: str                    # api | rss | dataset | portal
    category: str                # central_bank | legislation | analytics | ...
    url: str                     # шаблон/точка доступа
    rank: int = 1                # 1 — первичный/официальный, >=2 — вторичный
    terms_allow_automated: bool = True   # ToS допускает автоматический доступ
    geo: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FetchResult:
    """Итог одного обращения коннектора (успех или зафиксированная ошибка)."""

    source_key: str
    url: str
    ok: bool
    fetched_at: float
    content: str = ""
    content_type: str = "text"   # text | json | xml | html
    status: str = "ok"           # ok | http_error | timeout | banned | empty
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ==========================================================================
# Иммутабельное сырьё
# ==========================================================================
@dataclass(frozen=True)
class RawRecord:
    """Сырой payload источника — иммутабельный, контент-адресуемый (инвариант 3)."""

    source_key: str
    url: str
    category: str
    content: str
    content_type: str
    fetched_at: float
    id: str = ""

    def with_id(self) -> "RawRecord":
        # frozen dataclass: возвращаем копию с проставленным id
        rid = content_hash(self.source_key, self.url, self.content_type, self.content)
        return RawRecord(source_key=self.source_key, url=self.url,
                         category=self.category, content=self.content,
                         content_type=self.content_type,
                         fetched_at=self.fetched_at, id=rid)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "RawRecord":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


# ==========================================================================
# Нормализованные единицы
# ==========================================================================
@dataclass
class NormalizedRecord:
    """Машинная единица данных, извлечённая нормализатором из сырья."""

    key: str                     # "central_bank.inflation_rate" | заголовок
    kind: str                    # numeric | text | entity
    category: str
    source_key: str
    value: Any = None            # число (для numeric) или текст
    unit: str = ""
    published: str = ""          # ISO-дата, если известна
    url: str = ""
    confidence: float = 1.0
    raw_id: str = ""             # ссылка на RawRecord (провенанс)
    id: str = ""

    def with_id(self) -> "NormalizedRecord":
        self.id = content_hash(self.key, self.kind, self.source_key,
                               self.value, self.published)
        return self

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Fact:
    """Числовой/текстовый факт World State с провенансом."""

    key: str
    value: Any
    unit: str = ""
    category: str = ""
    source_key: str = ""
    published: str = ""
    confidence: float = 1.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Entity:
    """Разрешённая сущность (организация, продукт, регулятор и т.п.)."""

    id: str
    name: str
    etype: str = ""
    aliases: List[str] = field(default_factory=list)
    attributes: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ==========================================================================
# World State — версионированный слепок внешней среды
# ==========================================================================
@dataclass
class WorldState:
    """Версионированный, иммутабельный по публикации слепок среды (инвариант 4).

    ``version`` — контент-хэш содержимого (детерминирован: одинаковые факты →
    одна версия). ``numeric``/``text``/``provenance`` совместимы с машинным
    входом симуляции — это мост «WDE → ядро Iki» (симуляция потребляет только
    отсюда, инвариант 2).
    """

    geo: str
    facts: List[Fact] = field(default_factory=list)
    entities: List[Entity] = field(default_factory=list)
    created_at: float = 0.0
    record_count: int = 0
    sources_count: int = 0
    version: str = ""
    parent_version: str = ""     # предыдущая версия (иммутабельная история)
    meta: Dict[str, Any] = field(default_factory=dict)

    def compute_version(self) -> str:
        # str(value) в ключе сортировки — стабильно к разнотипным значениям
        # (numeric vs text), иначе сравнение кортежей может упасть на f.value
        payload = sorted((f.key, str(f.value), f.published, f.source_key)
                         for f in self.facts)
        ent = sorted((e.id, e.name) for e in self.entities)
        return "ws_" + content_hash(self.geo, payload, ent)[:16]

    def finalize(self, parent_version: str = "") -> "WorldState":
        self.record_count = len(self.facts)
        self.sources_count = len({f.source_key for f in self.facts if f.source_key})
        self.parent_version = parent_version
        self.version = self.compute_version()
        return self

    # -- мост к симуляции (машинный вход) --------------------------------
    @property
    def numeric(self) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for f in self.facts:
            if isinstance(f.value, (int, float)):
                out[f.key] = float(f.value)
        return out

    @property
    def text(self) -> Dict[str, str]:
        return {f.key: str(f.value) for f in self.facts
                if not isinstance(f.value, (int, float))}

    @property
    def provenance(self) -> Dict[str, Dict[str, str]]:
        return {f.key: {"source": f.source_key, "published": f.published,
                        "unit": f.unit} for f in self.facts}

    def to_machine_input(self) -> Dict[str, Any]:
        """Формат, совместимый с intake.MachineInput / внешним контуром ядра."""
        return {"geo": self.geo, "numeric": dict(self.numeric),
                "text": dict(self.text), "provenance": self.provenance,
                "world_state_version": self.version}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "geo": self.geo, "version": self.version,
            "parent_version": self.parent_version, "created_at": self.created_at,
            "record_count": self.record_count, "sources_count": self.sources_count,
            "facts": [f.to_dict() for f in self.facts],
            "entities": [e.to_dict() for e in self.entities],
            "meta": dict(self.meta),
        }
