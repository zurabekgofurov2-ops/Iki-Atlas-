"""Бизнес-аудит кабинета Атласа: кто/что/когда/зачем, append-only.

НЕ то же самое, что ``iki.metatron.audit`` (гос-аудит под мандатом+делом) —
тот пакет в этом форке отсутствует вовсе (см. README форка). Этот журнал
проще: без мандата и дела, только принадлежность действия конкретному
сотруднику кабинета. Тот же append-only NDJSON стиль, что ``decision/store.py``
и ``api/users.py`` — записи неизменяемы, только дописываются.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import config


class AuditLog:
    """Append-only журнал действий кабинета."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.audit_dir()
        self._path = self.root / "audit.ndjson"

    def record(self, actor: str, action: str, obj: str = "", reason: str = "",
              now: Optional[float] = None) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"ts": now if now is not None else time.time(),
                 "actor": actor, "action": action, "object": obj, "reason": reason}
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")

    def recent(self, limit: int = 200) -> List[Dict[str, Any]]:
        """Последние записи, НОВЫЕ первыми. Битые строки журнал не рушат."""
        if not self._path.exists():
            return []
        out: List[Dict[str, Any]] = []
        with self._path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        out.reverse()
        return out[:limit]


__all__ = ["AuditLog"]
