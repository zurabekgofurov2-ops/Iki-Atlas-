"""Контроль доступа к веб-серверу Iki — вход по TOTP-коду, сессия в cookie.

Зачем. Веб-сервер market-brain отдавал UI и API БЕЗ всякой проверки: кто дотянулся
до порта — тот и пользуется платформой. Для удалённого доступа из офиса (тем более к
надзорному контуру) это недопустимо. Здесь — минимальный, но настоящий гейт.

Модель — ОДИН метод входа (владелец продукта явно потребовал единственный способ
попасть в кабинет, вместо прежних двух параллельных: общий статический токен
и отдельный логин/пароль по личной учётке):

* **Код** — TOTP (RFC 6238, см. ``iki.api.totp``): 6 цифр, общий секрет на
  развёртывание, меняется каждые 30 секунд сам, без участия сервера. Секрет
  берётся из ``IKI_TOTP_SECRET`` или файла рядом с данными; если не задан,
  сервер отказывается стартовать открытым (см. лаунчер), кроме явного
  ``--open`` для локальной разработки.
* **Имя** — вместе с кодом входящий указывает своё имя (не пароль — просто
  для аудита: журнал должен различать, КТО из сотрудников что сделал, даже
  когда код у всех один и тот же). Имя не проверяется секретом — принадлежность
  к кабинету подтверждает ТОЛЬКО верный код.
* **Роль** — одна на всех, кто прошёл код: полный доступ. Владелец продукта
  явно отказался от многоуровневых ролей ради простоты одного развёртывания
  на одного клиента.
* **Сессия** — cookie ``iki_session`` = ``u:<user_id>:<exp>:HMAC(secret,...)``:
  привязана к конкретному имени (для аудита), подписана серверным секретом.
  Секрет случайный на запуск (рестарт разлогинивает — это приемлемо и даже
  полезно). Cookie — ``HttpOnly``, ``SameSite=Strict``.

Границы честности. Это защита ДОСТУПА к одно-арендному self-hosted серверу за
приватным каналом (VPN/туннель); публично сервер выставлять всё равно нельзя
(см. DEPLOY_REMOTE.md).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Optional

from . import totp

COOKIE_NAME = "iki_session"
DEFAULT_TTL_SECONDS = 12 * 3600      # смена длится смену; на утро — новый вход


class LoginThrottle:
    """Защита входа от перебора кода: лимит неудач на источник за окно.

    Код нельзя подобрать перебором (6 цифр — 10^6 вариантов на 30-секундное
    окно), если после нескольких промахов источник временно блокируется.
    Учёт по IP (в приватной сети — по устройству), в памяти, со скользящим
    окном. Успешный вход обнуляет счётчик.
    """

    def __init__(self, *, max_fails: int = 5, window: float = 300.0,
                 lock: float = 300.0) -> None:
        self._max = max_fails
        self._window = window
        self._lock = lock
        self._fails: dict = {}          # ip -> [время неудачи, ...]
        self._locked: dict = {}         # ip -> до какого времени заблокирован

    def blocked(self, ip: str, now: float) -> bool:
        until = self._locked.get(ip, 0.0)
        return now < until

    def record_fail(self, ip: str, now: float) -> None:
        hits = [t for t in self._fails.get(ip, []) if now - t < self._window]
        hits.append(now)
        self._fails[ip] = hits
        if len(hits) >= self._max:
            self._locked[ip] = now + self._lock
            self._fails[ip] = []

    def record_success(self, ip: str) -> None:
        self._fails.pop(ip, None)
        self._locked.pop(ip, None)


DEFAULT_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    # CSP: страница самодостаточна (inline-скрипты/стили), но НАРУЖУ ходить нельзя —
    # никаких внешних скриптов и никакой отправки данных на чужой хост (анти-эксфильтр)
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
        "form-action 'self'"),
}


def resolve_totp_secret(explicit: Optional[str], data_dir: Optional[Path]) -> str:
    """Секрет TOTP: явный → ``IKI_TOTP_SECRET`` → файл ``<data>/totp_secret`` → пусто.

    Пусто означает «гейт выключен» — лаунчер обязан это заметить и не поднимать
    открытый сервер наружу без явного согласия."""
    if explicit:
        return explicit
    env = os.environ.get("IKI_TOTP_SECRET", "").strip()
    if env:
        return env
    if data_dir is not None:
        f = Path(data_dir) / "totp_secret"
        if f.exists():
            return f.read_text(encoding="utf-8").strip()
    return ""


class AccessControl:
    """Гейт доступа: проверка TOTP-кода и выдача/проверка cookie-сессии."""

    def __init__(self, totp_secret: str, *, secret: Optional[bytes] = None,
                 ttl_seconds: int = DEFAULT_TTL_SECONDS,
                 period: int = totp.DEFAULT_PERIOD,
                 digits: int = totp.DEFAULT_DIGITS,
                 window: int = totp.DEFAULT_WINDOW) -> None:
        self._totp_secret = totp_secret or ""
        self._secret = secret if secret is not None else secrets.token_bytes(32)
        self._ttl = ttl_seconds
        self._period = period
        self._digits = digits
        self._window = window

    @property
    def enabled(self) -> bool:
        """Гейт активен, когда задан секрет TOTP. Пусто = открытый сервер
        (осознанный --open для дев-режима)."""
        return bool(self._totp_secret)

    # ------------------------------------------------------------------ код
    def check_code(self, presented: str) -> bool:
        """Верен ли предъявленный TOTP-код ПРЯМО СЕЙЧАС (± окно допуска)."""
        if not self._totp_secret:
            return False
        import time as _t
        return totp.verify_code(self._totp_secret, presented, at=_t.time(),
                                period=self._period, digits=self._digits,
                                window=self._window)

    # ---------------------------------------------------------------- сессия
    def _sign(self, exp: int) -> str:
        mac = hmac.new(self._secret, str(exp).encode("utf-8"), hashlib.sha256)
        return mac.hexdigest()

    # ---------------------------------------------------- разбор запроса
    def authed(self, cookie_header: Optional[str], now: float) -> bool:
        """Пропущен ли запрос: гейт выключен ИЛИ валидная именная сессия."""
        if not self.enabled:
            return True
        return self.session_user(cookie_header, now) is not None

    def set_cookie_header(self, value: str, *, secure: bool) -> str:
        """Строка заголовка ``Set-Cookie`` для сессии (HttpOnly, SameSite=Strict)."""
        parts = [f"{COOKIE_NAME}={value}", "Path=/", "HttpOnly",
                 "SameSite=Strict", f"Max-Age={self._ttl}"]
        if secure:                       # только по HTTPS (за TLS-туннелем)
            parts.append("Secure")
        return "; ".join(parts)

    def clear_cookie_header(self) -> str:
        return f"{COOKIE_NAME}=; Path=/; HttpOnly; Max-Age=0"

    # ------------------------------------------------- сессия ПОЛЬЗОВАТЕЛЯ
    # Единственный формат сессии — привязана к конкретному имени (см.
    # ``iki.api.users``), а не только "гейт открыт/закрыт" — так журнал аудита
    # всегда знает, КТО именно вошёл, даже когда код у всех один и тот же.
    def issue_user_session(self, user_id: str, now: float) -> str:
        exp = int(now) + self._ttl
        mac = hmac.new(self._secret, f"u:{user_id}:{exp}".encode("utf-8"),
                      hashlib.sha256)
        return f"u:{user_id}:{exp}:{mac.hexdigest()}"

    def valid_user_session(self, value: str, now: float) -> Optional[str]:
        """Валидная сессия пользователя -> user_id. Иначе None."""
        if not value or not value.startswith("u:"):
            return None
        parts = value.split(":", 3)
        if len(parts) != 4:
            return None
        _, user_id, exp_s, sig = parts
        try:
            exp = int(exp_s)
        except ValueError:
            return None
        if now >= exp:
            return None
        mac = hmac.new(self._secret, f"u:{user_id}:{exp}".encode("utf-8"),
                      hashlib.sha256)
        if not hmac.compare_digest(sig, mac.hexdigest()):
            return None
        return user_id

    def session_user(self, cookie_header: Optional[str], now: float
                     ) -> Optional[str]:
        """user_id из cookie, если это валидная пользовательская сессия."""
        if not cookie_header:
            return None
        jar = SimpleCookie()
        try:
            jar.load(cookie_header)
        except Exception:
            return None
        morsel = jar.get(COOKIE_NAME)
        if not morsel:
            return None
        return self.valid_user_session(morsel.value, now)


#: пути, доступные без входа: сама форма входа, приём кода, health-проба.
#: "/", "/app*" -- каркас SPA (app_atlas.html): вход теперь встроен В
#: страницу (fetch на /api/login), а не отдельная server-rendered форма, так
#: что сама разметка обязана грузиться ДО входа -- иначе показывать нечего.
#: Реальные данные при этом не утекают: разметка не содержит ничего личного,
#: всё приходит через /api/*, которые остаются под гейтом как и раньше.
PUBLIC_PATHS = frozenset({"/login", "/api/login", "/api/logout", "/healthz",
                         "/", "/index.html", "/app", "/app.html",
                         "/app_atlas.html", "/classic", "/classic.html"})


def login_page(error: bool = False) -> str:
    """Самодостаточная страница входа (без внешних ресурсов) — запасной путь
    без JS; основной вход — форма внутри app_atlas.html (fetch на /api/login)."""
    msg = ('<p class="err">Неверное имя или код.</p>' if error else "")
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Iki — вход</title>
<style>
 body{{font-family:Segoe UI,system-ui,sans-serif;background:#0f1216;color:#e8eaed;
   display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0}}
 form{{background:#171b21;padding:2.2em 2em;border-radius:12px;width:320px;
   box-shadow:0 8px 40px rgba(0,0,0,.5)}}
 h1{{font-size:1.2em;margin:0 0 .3em}} p.sub{{color:#9aa0a6;margin:.2em 0 1.4em;font-size:.9em}}
 input{{width:100%;box-sizing:border-box;padding:.7em;border-radius:8px;border:1px solid #2a2f37;
   background:#0f1216;color:#e8eaed;font-size:1em;margin-bottom:.6em}}
 button{{width:100%;margin-top:.4em;padding:.7em;border:0;border-radius:8px;
   background:#3b82f6;color:#fff;font-size:1em;cursor:pointer}}
 .err{{color:#f87171;font-size:.9em;margin:.6em 0 0}}
</style></head><body>
<form method="POST" action="/api/login">
 <h1>Iki</h1><p class="sub">Ваше имя и текущий код доступа (обновляется на сервере каждые 30 секунд).</p>
 <input type="text" name="name" placeholder="Ваше имя" autofocus autocomplete="name">
 <input type="text" name="code" placeholder="Код доступа" inputmode="numeric" pattern="[0-9]{{6}}" maxlength="6" autocomplete="one-time-code">
 <button type="submit">Войти</button>
 {msg}
</form></body></html>"""


__all__ = ["AccessControl", "resolve_totp_secret", "login_page", "COOKIE_NAME",
           "PUBLIC_PATHS", "DEFAULT_TTL_SECONDS", "LoginThrottle",
           "DEFAULT_SECURITY_HEADERS"]
