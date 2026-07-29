# -*- coding: utf-8 -*-
"""TOTP (RFC 6238) — единственный метод входа в платформу.

Зачем. До этого модуля было ДВА независимых способа получить полный доступ
к кабинету: (1) общий статический токен (``iki.api.access``, действовал
бессрочно, пока кто-то вручную не удалит файл секрета) и (2) логин/пароль по
личной учётке (``iki.api.users``). Владелец продукта явно потребовал ОДИН
метод входа: код, который меняется сам, без бессрочно годного секрета,
утечка которого опасна навсегда.

TOTP — тот же механизм, что Google Authenticator/Яндекс.Ключ: 6-значный код
из общего секрета и текущего времени, действует ровно ``period`` секунд (30 —
стандартная длительность: короче — человек не успевает прочитать и ввести;
у RFC 6238 короче 30 с практики нет). Реализация — ЧИСТЫЙ stdlib (``hmac``/
``hashlib``/``base64``), без внешней зависимости на весь вход в платформу.

Секрет — общий на развёртывание (та же модель "один клиент — один экземпляр",
что была у ``IKI_WEB_TOKEN``), но в отличие от него НЕ используется напрямую
как токен — из него каждые ``period`` секунд выводится новый предъявляемый
код. Утечка одного показанного кода бесполезна уже через ``period`` секунд
(плюс окно допуска на рассинхронизацию часов, см. ``verify_code``)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import Optional

#: длительность действия кода, секунд — стандарт RFC 6238/большинства
#: приложений-аутентификаторов; короче человек не успевает прочитать+ввести
DEFAULT_PERIOD = 30
DEFAULT_DIGITS = 6
#: допуск на рассинхронизацию часов клиент/сервер — ±1 период (итого до ~90с
#: практического окна: текущий + соседний период в любую сторону)
DEFAULT_WINDOW = 1


def generate_secret(n_bytes: int = 20) -> str:
    """Новый случайный секрет, Base32 (формат, который принимают все
    приложения-аутентификаторы, если понадобится QR-код в будущем)."""
    return base64.b32encode(secrets.token_bytes(n_bytes)).decode("ascii")


def _hotp(secret_b32: str, counter: int, digits: int) -> str:
    """HOTP (RFC 4226) — базовый механизм, на котором строится TOTP."""
    key = base64.b32decode(_pad(secret_b32.strip().upper()))
    msg = struct.pack(">Q", counter)
    mac = hmac.new(key, msg, hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code_int = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF)
    return str(code_int % (10 ** digits)).zfill(digits)


def _pad(b32: str) -> str:
    """Base32 требует длину, кратную 8 символам с '=' — секреты создаются
    у нас всегда корректной длины, но защищаемся от ручного ``IKI_TOTP_SECRET``
    без паддинга (человек мог скопировать без хвостовых '=')."""
    return b32 + "=" * (-len(b32) % 8)


def current_code(secret_b32: str, at: Optional[float] = None,
                 period: int = DEFAULT_PERIOD, digits: int = DEFAULT_DIGITS) -> str:
    """Код, действительный ПРЯМО СЕЙЧАС (или на момент ``at``)."""
    t = at if at is not None else time.time()
    counter = int(t // period)
    return _hotp(secret_b32, counter, digits)


def seconds_remaining(at: Optional[float] = None, period: int = DEFAULT_PERIOD) -> float:
    """Сколько секунд осталось у текущего кода — для отображения "обновится
    через N с" в консоли/интерфейсе."""
    t = at if at is not None else time.time()
    return period - (t % period)


def verify_code(secret_b32: str, code: str, at: Optional[float] = None,
                period: int = DEFAULT_PERIOD, digits: int = DEFAULT_DIGITS,
                window: int = DEFAULT_WINDOW) -> bool:
    """Код верен для ТЕКУЩЕГО периода ИЛИ соседних в пределах ``window``
    (допуск на рассинхронизацию часов клиент/сервер — без него платформа
    честно работала бы, только если часы обеих сторон идеально совпадают).
    Сравнение — в постоянное время (не по первому несовпадению), чтобы не
    дать боковой канал по времени ответа."""
    if not secret_b32 or not code:
        return False
    t = at if at is not None else time.time()
    base_counter = int(t // period)
    code = code.strip()
    ok = False
    for delta in range(-window, window + 1):
        expected = _hotp(secret_b32, base_counter + delta, digits)
        if hmac.compare_digest(expected, code):
            ok = True   # не return сразу -- держим постоянное число HOTP-вычислений
    return ok


__all__ = ["generate_secret", "current_code", "verify_code", "seconds_remaining",
           "DEFAULT_PERIOD", "DEFAULT_DIGITS", "DEFAULT_WINDOW"]
