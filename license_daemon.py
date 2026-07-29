# -*- coding: utf-8 -*-
"""Периодическая проверка лицензии — первая линия защиты от неавторизованного
использования копии платформы (см. iki/license.py про три состояния и почему
не два).

Тот же контракт тестируемости, что у остальных демонов платформы:
``run_once()`` — чистая функция от инъецированного ``check_fn``, без сна и
потока; ``start()``/``stop()`` — тонкая обёртка потоком.

Честная граница: сервера лицензий («мать») физически не существует нигде в
этой кодовой базе. Без инъецированного ``check_fn`` демон честно получает
UNREACHABLE на каждом проходе (см. ``license.no_transport_checker``) и,
согласно консервативному дефолту ниже, НИКОГДА не останавливает платформу
только из-за недостижимости сервера — только по ЯВНОМУ отзыву."""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from .license import REVOKED, UNREACHABLE, VALID, CheckFn, LicenseStatus, no_transport_checker


class LicenseDaemon:
    """Фоновая проверка лицензии. НЕ выполняет никаких деструктивных действий
    сама — только вызывает ``on_revoked``, решение о том, что делать при
    отзыве (мягкая остановка приёма новых запросов и т.п.), остаётся за
    вызывающим кодом (см. ``server.py``), не внутри демона."""

    def __init__(self, *, license_key: str,
                 check_fn: Optional[CheckFn] = None,
                 max_unreachable_before_warn: int = 0,
                 clock: Callable[[], float] = time.time,
                 on_revoked: Optional[Callable[[LicenseStatus], None]] = None,
                 on_unreachable: Optional[Callable[[int], None]] = None):
        self.license_key = license_key
        self.check_fn = check_fn or no_transport_checker
        #: 0 = никогда не считать длинную недостижимость особым событием --
        #: консервативный дефолт: сетевой сбой сам по себе НЕ повод для
        #: тревоги, тем более для остановки. > 0 -- порог для on_unreachable
        #: (уведомление, НЕ остановка -- остановка только по REVOKED).
        self.max_unreachable_before_warn = max_unreachable_before_warn
        self._clock = clock
        self._on_revoked = on_revoked
        self._on_unreachable = on_unreachable
        self._consecutive_unreachable = 0
        self._last_status: Optional[LicenseStatus] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_flag = threading.Event()

    @property
    def last_status(self) -> Optional[LicenseStatus]:
        return self._last_status

    def run_once(self) -> LicenseStatus:
        now = self._clock()
        try:
            status = self.check_fn(self.license_key)
        except Exception as e:
            status = LicenseStatus(state=UNREACHABLE, reason=f"ошибка проверки: {e}")
        status.checked_at = now
        self._last_status = status

        if status.state == VALID:
            self._consecutive_unreachable = 0
        elif status.state == UNREACHABLE:
            self._consecutive_unreachable += 1
            if (self.max_unreachable_before_warn
                    and self._consecutive_unreachable >= self.max_unreachable_before_warn
                    and self._on_unreachable):
                self._on_unreachable(self._consecutive_unreachable)
        elif status.state == REVOKED:
            self._consecutive_unreachable = 0
            if self._on_revoked:
                self._on_revoked(status)
        return status

    # -- управление потоком (рантайм; тесты используют run_once() напрямую) --
    def start(self, wake_interval: float = 3600.0) -> None:
        if self._thread is not None:
            return
        self._stop_flag.clear()

        def loop():
            while not self._stop_flag.is_set():
                try:
                    self.run_once()
                except Exception:
                    pass   # один сбойный проход не должен убить демон навсегда
                self._stop_flag.wait(wake_interval)

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_flag.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None


__all__ = ["LicenseDaemon"]
