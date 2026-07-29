"""Хранилище онтологии — append-only журналы версий объектов, связей, действий.

Тот же принцип, что у ``brain.stores``/``wde``: журнал ``*.ndjson`` append-only,
версии иммутабельны (полный лайндж правок — откат возможен), текущее состояние =
последняя версия на ``oid``. Действия пишут новые версии, инференс/чтение берут
текущий срез. Чистый stdlib, детерминированно, офлайн.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

from .. import config
from .schema import ObjectInstance, LinkInstance, ActionEffect


class OntologyStore:
    """Версии объектов + связи + леджер эффектов (append-only)."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.ontology_dir()

    def _p(self, name: str) -> Path:
        return self.root / name

    def _append(self, name: str, record: Dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self._p(name).open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False,
                               separators=(",", ":")) + "\n")

    def _read(self, name: str) -> List[Dict]:
        p = self._p(name)
        if not p.exists():
            return []
        out: List[Dict] = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    # -- объекты (каждая версия дописывается) ------------------------------
    def put_object(self, obj: ObjectInstance) -> str:
        self._append("objects.ndjson", obj.to_dict())
        return obj.version

    def all_object_versions(self) -> List[ObjectInstance]:
        return [ObjectInstance.from_dict(r) for r in self._read("objects.ndjson")]

    def current_objects(self) -> Dict[str, ObjectInstance]:
        """Текущий срез: последняя версия на каждый oid (порядок дозаписи)."""
        cur: Dict[str, ObjectInstance] = {}
        for o in self.all_object_versions():
            cur[o.oid] = o
        return cur

    def get(self, oid: str) -> Optional[ObjectInstance]:
        return self.current_objects().get(oid)

    def history(self, oid: str) -> List[ObjectInstance]:
        return [o for o in self.all_object_versions() if o.oid == oid]

    # -- связи -------------------------------------------------------------
    def put_link(self, link: LinkInstance) -> str:
        self._append("links.ndjson", link.to_dict())
        return link.lid

    def links(self) -> List[LinkInstance]:
        # дедуп по lid (идемпотентность повторной вставки)
        seen: Dict[str, LinkInstance] = {}
        for r in self._read("links.ndjson"):
            li = LinkInstance.from_dict(r)
            seen[li.lid] = li
        return list(seen.values())

    def links_from(self, oid: str, link_key: Optional[str] = None) -> List[LinkInstance]:
        return [l for l in self.links() if l.src_oid == oid  # noqa: E741
                and (link_key is None or l.link_key == link_key)]

    # -- леджер действий ---------------------------------------------------
    def append_effect(self, eff: ActionEffect) -> str:
        self._append("effects.ndjson", eff.to_dict())
        return eff.eid

    def effects(self, oid: Optional[str] = None) -> List[ActionEffect]:
        out = [ActionEffect.from_dict(r) for r in self._read("effects.ndjson")]
        return [e for e in out if oid is None or e.oid == oid]


__all__ = ["OntologyStore"]
