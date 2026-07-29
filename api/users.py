"""Кабинетные пользователи Атласа — только ИМЕНА для аудита, без паролей/ролей.

Вход в кабинет — единственный метод, TOTP-код (см. ``iki.api.access``/
``iki.api.totp``): общий код на всё развёртывание, знает вся команда. Этот
модуль НЕ проверяет пароль (его больше нет) и не различает права доступа
(роль тоже убрана по требованию владельца продукта — один уровень доступа
для всех, кто прошёл код). Он решает только одну задачу: журнал аудита
обязан знать, КТО из сотрудников что сделал, даже когда код входа общий —
поэтому вместе с кодом входящий называет своё имя, и это имя привязывается
к сессии.

Раньше здесь были личные учётки с паролем (PBKDF2-хэш) и 4 уровня ролей
(full/exec/analyst/viewer) — второй, параллельный общему токену способ
входа. Оба заменены на единственный метод (см. ``access.py``): убраны
пароли, роли и связанный RBAC (``iki_core.iam.rbac``) — они здесь были не
нужны без множественных уровней доступа.

Хранилище — append-only NDJSON (тот же стиль, что ``decision/store.py``):
события ``created``/``login`` переигрываются в in-memory индекс при загрузке.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import config


@dataclass
class User:
    user_id: str
    display_name: str
    created_at: float
    last_login: Optional[float] = None

    def to_public_dict(self) -> Dict[str, Any]:
        return {"user_id": self.user_id, "display_name": self.display_name,
                "created_at": self.created_at, "last_login": self.last_login}


class UserStore:
    """Append-only NDJSON-реестр ИМЁН, известных кабинету. Переигрывается в память.

    Не гейт доступа (тот — TOTP-код, см. ``access.py``) — просто роспись
    "кто есть кто" для аудита. Имя, ещё не встречавшееся при входе, честно
    регистрируется автоматически (см. ``server.py::_handle_login``) — нет
    отдельного понятия "администратор создаёт учётки", раз доступ у всех
    один и тот же после верного кода."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.users_dir()
        self._path = self.root / "users.ndjson"
        self._by_id: Dict[str, User] = {}
        self._by_name: Dict[str, str] = {}   # display_name.lower() -> user_id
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
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = ev.get("kind")
                if kind == "created":
                    u = User(user_id=ev["user_id"], display_name=ev["display_name"],
                             created_at=ev["at"])
                    self._by_id[u.user_id] = u
                    self._by_name[u.display_name.strip().lower()] = u.user_id
                elif kind == "login":
                    u = self._by_id.get(ev.get("user_id"))
                    if u:
                        u.last_login = ev["at"]

    def _append(self, obj: Dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        with self._path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    # -- запись -------------------------------------------------------------
    def create(self, display_name: str, now: Optional[float] = None) -> User:
        name = display_name.strip()
        if not name:
            raise ValueError("имя не может быть пустым")
        key = name.lower()
        existing = self._by_name.get(key)
        if existing:
            return self._by_id[existing]     # то же имя -- та же личность, не дубликат
        now = now if now is not None else time.time()
        u = User(user_id=uuid.uuid4().hex, display_name=name, created_at=now)
        self._append({"kind": "created", "user_id": u.user_id,
                     "display_name": u.display_name, "at": now})
        self._by_id[u.user_id] = u
        self._by_name[key] = u.user_id
        return u

    def record_login(self, user_id: str, now: Optional[float] = None) -> None:
        now = now if now is not None else time.time()
        self._append({"kind": "login", "user_id": user_id, "at": now})
        u = self._by_id.get(user_id)
        if u:
            u.last_login = now

    # -- чтение ---------------------------------------------------------
    def get(self, user_id: str) -> Optional[User]:
        return self._by_id.get(user_id)

    def by_name(self, display_name: str) -> Optional[User]:
        uid = self._by_name.get(display_name.strip().lower())
        return self._by_id.get(uid) if uid else None

    def all(self) -> List[User]:
        return sorted(self._by_id.values(), key=lambda u: u.created_at)

    def is_empty(self) -> bool:
        return not self._by_id

    # -- вход -------------------------------------------------------------
    def login(self, display_name: str, now: Optional[float] = None) -> User:
        """Найти существующего по имени или зарегистрировать нового, отметить
        вход. TOTP-код уже проверен вызывающим (``server.py``) — здесь только
        разрешение имени в личность для аудита, не аутентификация."""
        u = self.by_name(display_name) or self.create(display_name, now)
        self.record_login(u.user_id, now)
        return u


__all__ = ["User", "UserStore"]
