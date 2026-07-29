"""Схемы кинетической онтологии — объекты, связи, действия, аудит.

Онтология поверх ``wde``: типы объектов со схемой свойств, типизированные связи и
ДЕЙСТВИЯ, которые пишут обратно в состояние и запускают симуляцию. Тот же линидж,
что во всём Iki: контент-хэш id (без времени, ``wde.model.content_hash``),
иммутабельные версии.

Идентичность объекта двухуровневая (как в Foundry):
* ``oid`` — СТАБИЛЬНАЯ логическая личность объекта = hash(type_key, primary_key);
  правки свойств её не меняют (Asset #731 остаётся Asset #731);
* ``version`` — контент-id КОНКРЕТНОГО состояния = hash(oid, props); каждая
  запись-действие даёт новую версию при том же ``oid`` (полный лайндж правок).
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from ..wde.model import content_hash


# ==========================================================================
# Схема свойств и типы объектов/связей
# ==========================================================================
@dataclass(frozen=True)
class PropertySpec:
    name: str
    ptype: str = "string"        # string | number | bool | geo | enum
    required: bool = False
    is_title: bool = False       # свойство-заголовок (человекочитаемое имя)
    unit: str = ""
    choices: tuple = ()          # для enum

    def coerce(self, value: Any) -> Any:
        if value is None:
            return None
        if self.ptype == "number":
            return float(value)
        if self.ptype == "bool":
            return bool(value)
        return str(value) if self.ptype in ("string", "geo", "enum") else value

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ObjectType:
    key: str                     # "Asset" | "CreditMarket" | "Portfolio"
    title: str
    properties: tuple = ()       # tuple[PropertySpec]
    primary_key: str = "pk"      # имя свойства-первичного ключа (личность)

    def prop(self, name: str) -> Optional[PropertySpec]:
        for p in self.properties:
            if p.name == name:
                return p
        return None

    def validate(self, props: Dict[str, Any]) -> Dict[str, Any]:
        """Коэрция + проверка обязательных. Неизвестные свойства отбрасываются."""
        out: Dict[str, Any] = {}
        for p in self.properties:
            if p.name in props and props[p.name] is not None:
                out[p.name] = p.coerce(props[p.name])
            elif p.required:
                raise ValueError(f"{self.key}: обязательное свойство '{p.name}' отсутствует")
        return out

    def to_dict(self) -> Dict[str, Any]:
        return {"key": self.key, "title": self.title,
                "primary_key": self.primary_key,
                "properties": [p.to_dict() for p in self.properties]}


@dataclass(frozen=True)
class LinkType:
    key: str                     # "Contains" | "Delivers" | "DependsOn"
    title: str
    source_type: str             # ObjectType.key
    target_type: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ==========================================================================
# Инстансы объектов и связей (иммутабельные, версионированные)
# ==========================================================================
@dataclass
class ObjectInstance:
    type_key: str
    pk: str                      # значение первичного ключа (личность в рамках типа)
    props: Dict[str, Any] = field(default_factory=dict)
    version_note: str = ""
    parent_version: str = ""     # предыдущая версия этого же oid (лайндж правок)
    oid: str = ""                # стабильная личность
    version: str = ""            # контент-id состояния

    def __post_init__(self) -> None:
        if not self.oid:
            self.oid = "o_" + content_hash(self.type_key, self.pk)[:14]
        self.version = "v_" + content_hash(self.oid, self.props)[:14]

    def with_props(self, new_props: Dict[str, Any], note: str = "") -> "ObjectInstance":
        """Новая ВЕРСИЯ того же объекта (oid стабилен, лайндж связан)."""
        return ObjectInstance(type_key=self.type_key, pk=self.pk,
                              props=dict(new_props), version_note=note,
                              parent_version=self.version)

    def to_dict(self) -> Dict[str, Any]:
        return {"type_key": self.type_key, "pk": self.pk, "props": self.props,
                "version_note": self.version_note,
                "parent_version": self.parent_version,
                "oid": self.oid, "version": self.version}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ObjectInstance":
        return cls(type_key=d["type_key"], pk=d["pk"], props=dict(d.get("props", {})),
                   version_note=d.get("version_note", ""),
                   parent_version=d.get("parent_version", ""))


@dataclass
class LinkInstance:
    link_key: str
    src_oid: str
    dst_oid: str
    lid: str = ""

    def __post_init__(self) -> None:
        if not self.lid:
            self.lid = "l_" + content_hash(self.link_key, self.src_oid, self.dst_oid)[:14]

    def to_dict(self) -> Dict[str, Any]:
        return {"link_key": self.link_key, "src_oid": self.src_oid,
                "dst_oid": self.dst_oid, "lid": self.lid}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "LinkInstance":
        return cls(link_key=d["link_key"], src_oid=d["src_oid"], dst_oid=d["dst_oid"])


# ==========================================================================
# Действия (кинетика) и их аудит
# ==========================================================================
@dataclass(frozen=True)
class ActionType:
    key: str                     # "UpdateForecast" | "RaiseRate" | "OptimizePortfolio"
    title: str
    target_type: str             # над каким типом объекта применяется
    effect_ref: str              # имя эффект-функции в actions.EFFECTS
    params: tuple = ()           # tuple[PropertySpec]
    writes: tuple = ()           # какие свойства может записать (для читаемости/аудита)
    triggers_sim: bool = False   # запускает ли каскад-симуляцию «Мозга»

    def to_dict(self) -> Dict[str, Any]:
        return {"key": self.key, "title": self.title, "target_type": self.target_type,
                "effect_ref": self.effect_ref, "triggers_sim": self.triggers_sim,
                "writes": list(self.writes),
                "params": [p.to_dict() for p in self.params]}


@dataclass
class ActionEffect:
    """Аудит-запись применения действия: диф состояния + провенанс + ссылка на сим."""
    action_key: str
    oid: str
    params: Dict[str, Any]
    before_version: str
    after_version: str
    diff: Dict[str, Any]                          # prop -> [before, after]
    sim: Dict[str, Any] = field(default_factory=dict)
    applied_at: float = 0.0                       # аудит-время (в id НЕ входит)
    eid: str = ""

    def __post_init__(self) -> None:
        if not self.eid:
            self.eid = "e_" + content_hash(self.action_key, self.oid,
                                           self.before_version, self.after_version,
                                           self.params)[:14]

    def to_dict(self) -> Dict[str, Any]:
        return {"action_key": self.action_key, "oid": self.oid, "params": self.params,
                "before_version": self.before_version, "after_version": self.after_version,
                "diff": self.diff, "sim": self.sim, "applied_at": self.applied_at,
                "eid": self.eid}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ActionEffect":
        return cls(action_key=d["action_key"], oid=d["oid"], params=dict(d.get("params", {})),
                   before_version=d.get("before_version", ""),
                   after_version=d.get("after_version", ""),
                   diff=dict(d.get("diff", {})), sim=dict(d.get("sim", {})),
                   applied_at=d.get("applied_at", 0.0))


__all__ = ["PropertySpec", "ObjectType", "LinkType", "ObjectInstance",
           "LinkInstance", "ActionType", "ActionEffect"]
