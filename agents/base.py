"""Базовая абстракция гетерогенного агента — типизированная сущность экономики.

«Всевидящее око» госпланирования требует, чтобы агент был не только человеком, а
любой действующей сущностью: человек, фирма, домохозяйство, фонд, организация,
техника/оборудование, продукт. У каждой — свои атрибуты и своё поведение (реакция
на сценарий), но единый интерфейс, чтобы движок/каскад работали над смесью типов.

Инвариант: «человек» делегирует в ВЕРИФИЦИРОВАННЫЙ движок (не игрушка); остальные
типы несут first-cut поведенческие приоры (уровень candidate — прозрачно помечены),
которые калибруются позже реальными исходами, как граф механизмов «Мозга».
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Dict, List, Tuple

from ..wde.model import content_hash


#: виды сущностей (расширяемо)
KINDS = ("person", "firm", "household", "fund", "organization", "asset", "product")


@dataclass
class Entity:
    """Типизированная сущность экономики: вид + атрибуты + типизированные связи."""
    kind: str
    attrs: Dict[str, Any] = field(default_factory=dict)
    links: List[Tuple[str, str]] = field(default_factory=list)  # (rel, target_eid)
    label: str = ""
    eid: str = ""

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"неизвестный вид сущности '{self.kind}'")
        if not self.eid:
            self.eid = self.kind[0] + "_" + content_hash(self.kind, self.label,
                                                         self.attrs)[:14]

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "attrs": self.attrs, "links": self.links,
                "label": self.label, "eid": self.eid}


@dataclass
class EntityResponse:
    """Ответ сущности на сценарий: склонность [0,1] + драйверы + эмиссии соседям."""
    eid: str
    kind: str
    propensity: float                      # 0..1 (склонность «да»/принять/действовать)
    adopt: bool
    drivers: Dict[str, float] = field(default_factory=dict)
    emits: Dict[str, float] = field(default_factory=dict)  # сигналы связанным сущностям

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


#: реестр поведения по виду сущности: fn(entity, ctx) -> EntityResponse
BEHAVIORS: Dict[str, Callable[["Entity", Dict[str, Any]], "EntityResponse"]] = {}


def register_behavior(kind: str, fn: Callable) -> None:
    BEHAVIORS[kind] = fn


def respond(entity: Entity, ctx: Dict[str, Any]) -> EntityResponse:
    """Единый вход: посчитать реакцию сущности на контекст сценария."""
    fn = BEHAVIORS.get(entity.kind)
    if fn is None:
        return EntityResponse(entity.eid, entity.kind, 0.5, False,
                              {"note": 0.0})
    return fn(entity, ctx)


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


__all__ = ["KINDS", "Entity", "EntityResponse", "BEHAVIORS",
           "register_behavior", "respond", "_clamp01"]
