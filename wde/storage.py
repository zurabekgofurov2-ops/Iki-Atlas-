"""Хранилища WDE: иммутабельное сырьё (модуль 6) + версии World State (модуль 14).

* ``RawStore`` — append-only, контент-адресуемое хранилище сырья: запись
  идемпотентна по id (контент-хэш), существующее НИКОГДА не перезаписывается
  (инвариант 3 «сырьё иммутабельно»); полный аудит-след сохраняется.
* ``WorldStateStore`` — журнал версий World State (append-only) + атомарный
  указатель ACTIVE (tmp+os.replace): каждая публикация версионируется
  (инвариант 4), история иммутабельна, откат возможен.

Всё — локальный NDJSON в ``config.wde_dir()``; никакой сети.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

from .. import config
from .model import RawRecord, WorldState, Fact, Entity


class RawStore:
    """Иммутабельное контент-адресуемое хранилище сырья."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else (config.wde_dir() / "raw")

    def _path(self, geo: str) -> Path:
        return self.root / f"{(geo or 'GLOBAL').upper()}.raw.ndjson"

    def _known_ids(self, geo: str) -> set:
        p = self._path(geo)
        if not p.exists():
            return set()
        ids = set()
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and obj.get("id"):   # не-dict строки пропускаем
                ids.add(obj["id"])
        return ids

    def put(self, geo: str, records: List[RawRecord]) -> int:
        """Сохранить сырьё (идемпотентно по контент-хэшу). Вернуть число новых."""
        p = self._path(geo)
        p.parent.mkdir(parents=True, exist_ok=True)
        known = self._known_ids(geo)
        added = 0
        with p.open("a", encoding="utf-8") as f:
            for r in records:
                r = r if r.id else r.with_id()
                if r.id in known:
                    continue                   # иммутабельно: не дублируем
                f.write(json.dumps(r.to_dict(), ensure_ascii=False,
                                   separators=(",", ":")) + "\n")
                known.add(r.id)
                added += 1
        return added

    def load(self, geo: str) -> List[RawRecord]:
        p = self._path(geo)
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                try:
                    out.append(RawRecord.from_dict(obj))
                except (TypeError, ValueError):
                    continue                    # неполная схема — пропускаем
        return out

    def count(self, geo: str) -> int:
        return len(self._known_ids(geo))


class WorldStateStore:
    """Версионированное хранилище World State (журнал версий + ACTIVE)."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else (config.wde_dir() / "world_state")

    def _journal(self, geo: str) -> Path:
        return self.root / f"{(geo or 'GLOBAL').upper()}.worldstate.ndjson"

    def _active_ptr(self, geo: str) -> Path:
        return self.root / f"{(geo or 'GLOBAL').upper()}.worldstate.ACTIVE"

    def publish(self, ws: WorldState) -> str:
        """Опубликовать версию (append) и сделать её активной. Идемпотентно."""
        self.root.mkdir(parents=True, exist_ok=True)
        if not self.has_version(ws.geo, ws.version):
            with self._journal(ws.geo).open("a", encoding="utf-8") as f:
                f.write(json.dumps(ws.to_dict(), ensure_ascii=False,
                                   separators=(",", ":")) + "\n")
        self._set_active(ws.geo, ws.version)
        return ws.version

    def _set_active(self, geo: str, version: str) -> None:
        ptr = self._active_ptr(geo)
        ptr.parent.mkdir(parents=True, exist_ok=True)
        tmp = ptr.with_suffix(".ACTIVE.tmp")
        tmp.write_text(version, encoding="utf-8")
        os.replace(tmp, ptr)

    def _all(self, geo: str) -> List[Dict]:
        p = self._journal(geo)
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):           # не-dict строки пропускаем
                out.append(obj)
        return out

    def has_version(self, geo: str, version: str) -> bool:
        return any(d.get("version") == version for d in self._all(geo))

    @staticmethod
    def _from_dict(d: Dict) -> WorldState:
        ws = WorldState(
            geo=d.get("geo", ""),
            facts=[Fact(**{k: v for k, v in f.items()
                          if k in Fact.__dataclass_fields__})
                   for f in d.get("facts", [])],
            entities=[Entity(**{k: v for k, v in e.items()
                              if k in Entity.__dataclass_fields__})
                      for e in d.get("entities", [])],
            created_at=d.get("created_at", 0.0),
            record_count=d.get("record_count", 0),
            sources_count=d.get("sources_count", 0),
            version=d.get("version", ""),
            parent_version=d.get("parent_version", ""),
            meta=d.get("meta", {}))
        return ws

    def active_version(self, geo: str) -> str:
        ptr = self._active_ptr(geo)
        return ptr.read_text(encoding="utf-8").strip() if ptr.exists() else ""

    def load_active(self, geo: str) -> Optional[WorldState]:
        v = self.active_version(geo)
        return self.load_version(geo, v) if v else None

    def load_version(self, geo: str, version: str) -> Optional[WorldState]:
        for d in self._all(geo):
            if d.get("version") == version:
                return self._from_dict(d)
        return None

    def history(self, geo: str) -> List[str]:
        return [d.get("version", "") for d in self._all(geo)]
