"""Рантайм кинетической онтологии — применение действий с write-back и симуляцией.

``Ontology`` держит реестры типов (объекты/связи/действия) и стор инстансов. Метод
:meth:`Ontology.apply_action` — сердце кинетики: валидирует действие над объектом,
считает эффект (чистая функция + инъецируемый симулятор), публикует НОВУЮ версию
объекта (oid стабилен) и дописывает аудит-запись эффекта. Детерминированно; время
только в аудит-поле, в id не входит.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

from .schema import (ObjectType, LinkType, ActionType, ObjectInstance,
                     LinkInstance, ActionEffect)
from .store import OntologyStore
from .actions import EFFECTS


class ActionContext:
    """Контекст эффекта: симулятор + доступ к связям онтологии."""

    def __init__(self, ontology: "Ontology", simulate: Callable):
        self._onto = ontology
        self.simulate = simulate

    def linked_markets(self, oid: str, link_key: str = "Contains") -> List[ObjectInstance]:
        out: List[ObjectInstance] = []
        for li in self._onto.store.links_from(oid, link_key):
            obj = self._onto.store.get(li.dst_oid)
            if obj is not None:
                out.append(obj)
        return out


class Ontology:
    """Кинетическая онтология: типы + инстансы + действия над ``wde``-линиджем."""

    def __init__(self, store: Optional[OntologyStore] = None,
                 simulator: Optional[Callable] = None,
                 clock: Callable[[], float] = time.time):
        self.store = store or OntologyStore()
        self.object_types: Dict[str, ObjectType] = {}
        self.link_types: Dict[str, LinkType] = {}
        self.action_types: Dict[str, ActionType] = {}
        self._simulator = simulator
        self._clock = clock

    # -- регистрация типов -------------------------------------------------
    def register_object_type(self, t: ObjectType) -> None:
        self.object_types[t.key] = t

    def register_link_type(self, t: LinkType) -> None:
        self.link_types[t.key] = t

    def register_action_type(self, t: ActionType) -> None:
        if t.effect_ref not in EFFECTS:
            raise ValueError(f"неизвестный эффект '{t.effect_ref}' действия {t.key}")
        self.action_types[t.key] = t

    def set_simulator(self, simulate: Callable) -> None:
        self._simulator = simulate

    # -- инстансы ----------------------------------------------------------
    def create_object(self, type_key: str, pk: str,
                      props: Dict[str, Any], note: str = "seed") -> ObjectInstance:
        ot = self.object_types.get(type_key)
        if ot is None:
            raise ValueError(f"неизвестный тип объекта '{type_key}'")
        props = {**props, ot.primary_key: str(pk)}   # pk — тоже свойство (личность)
        obj = ObjectInstance(type_key=type_key, pk=str(pk),
                             props=ot.validate(props), version_note=note)
        self.store.put_object(obj)
        return obj

    def link(self, link_key: str, src: ObjectInstance, dst: ObjectInstance) -> LinkInstance:
        lt = self.link_types.get(link_key)
        if lt is None:
            raise ValueError(f"неизвестный тип связи '{link_key}'")
        if src.type_key != lt.source_type or dst.type_key != lt.target_type:
            raise ValueError(
                f"связь {link_key}: ожидалось {lt.source_type}->{lt.target_type}, "
                f"получено {src.type_key}->{dst.type_key}")
        li = LinkInstance(link_key=link_key, src_oid=src.oid, dst_oid=dst.oid)
        self.store.put_link(li)
        return li

    def get(self, oid: str) -> Optional[ObjectInstance]:
        return self.store.get(oid)

    # -- КИНЕТИКА: применение действия ------------------------------------
    def apply_action(self, action_key: str, oid: str,
                     params: Optional[Dict[str, Any]] = None,
                     simulator: Optional[Callable] = None) -> Dict[str, Any]:
        """Применить действие к объекту: эффект → новая версия → аудит-запись."""
        at = self.action_types.get(action_key)
        if at is None:
            raise ValueError(f"неизвестное действие '{action_key}'")
        cur = self.store.get(oid)
        if cur is None:
            raise ValueError(f"объект '{oid}' не найден")
        if cur.type_key != at.target_type:
            raise ValueError(f"{action_key} применимо к {at.target_type}, "
                             f"а объект типа {cur.type_key}")
        sim = simulator or self._simulator
        if at.triggers_sim and sim is None:
            raise ValueError(f"{action_key} требует симулятор (запускает каскад)")
        ctx = ActionContext(self, sim)

        # Валидация/коэрция параметров действия против ActionType.params:
        # required обязателен, значения приводятся к типу (code-review #15).
        params = dict(params or {})
        for pspec in at.params:
            if pspec.name in params and params[pspec.name] is not None:
                params[pspec.name] = pspec.coerce(params[pspec.name])
            elif pspec.required:
                raise ValueError(f"{action_key}: обязательный параметр "
                                 f"'{pspec.name}' отсутствует")
        effect = EFFECTS[at.effect_ref]
        new_props, sim_meta = effect(cur, params, ctx)

        ot = self.object_types[cur.type_key]
        new_props = ot.validate(new_props)
        new_obj = cur.with_props(new_props, note=action_key)
        self.store.put_object(new_obj)

        diff = {k: [cur.props.get(k), new_props.get(k)]
                for k in sorted(set(cur.props) | set(new_props))
                if cur.props.get(k) != new_props.get(k)}
        eff = ActionEffect(action_key=action_key, oid=oid, params=params,
                           before_version=cur.version, after_version=new_obj.version,
                           diff=diff, sim=_trim_sim(sim_meta),
                           applied_at=self._clock())
        self.store.append_effect(eff)
        return {"object": new_obj, "effect": eff, "sim": sim_meta, "diff": diff}


def _trim_sim(sim: Dict[str, Any]) -> Dict[str, Any]:
    """Сжать sim-мету до аудита (без тяжёлых массивов)."""
    keep = ("forecast_engine", "forecast_integrated", "consensus", "decision",
            "delta", "chosen", "options", "contradiction", "confidence_shift",
            "top_chain")
    return {k: sim[k] for k in keep if k in sim}


__all__ = ["Ontology", "ActionContext"]
