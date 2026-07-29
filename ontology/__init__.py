"""Кинетическая онтология Iki — объекты/связи/действия поверх ``wde``, за флагом.

Объекты со схемой свойств, типизированные связи и ДЕЙСТВИЯ, которые пишут обратно
в состояние (иммутабельные версии, контент-хэш линидж) и запускают каскад-симуляцию
«Мозга». Превращает «модели рядом с данными» в операционную систему решений:
действие над объектом → симуляция → write-back → аудит-леджер.

За флагом ``IKI_ONTOLOGY`` (по умолчанию выкл): при OFF пакет не импортируется,
поток и выдача Iki байт-в-байт прежние. Импорт фасада лёгкий (ленивая подгрузка
движка-симулятора). Основная точка входа — :class:`Ontology` и :func:`build_seed_ontology`.
"""

from __future__ import annotations

from typing import Any

from .schema import (PropertySpec, ObjectType, LinkType, ObjectInstance,
                     LinkInstance, ActionType, ActionEffect)
from .store import OntologyStore
from .kinetic import Ontology, ActionContext


def default_simulator(**kw: Any):
    """Ленивая фабрика движкового симулятора (тянет «Мозг» только при вызове)."""
    from .simulate import EngineSimulator
    return EngineSimulator(**kw)


def build_seed_ontology(store=None, simulator=None) -> Ontology:
    from .seed import build_seed_ontology as _impl
    return _impl(store=store, simulator=simulator)


__all__ = ["PropertySpec", "ObjectType", "LinkType", "ObjectInstance",
           "LinkInstance", "ActionType", "ActionEffect", "OntologyStore",
           "Ontology", "ActionContext", "default_simulator", "build_seed_ontology"]
