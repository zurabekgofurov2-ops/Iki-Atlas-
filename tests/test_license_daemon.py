# -*- coding: utf-8 -*-
"""Шестой автономный контур платформы: LicenseDaemon. run_once() -- чистая
функция (check_fn/clock инъецируются), start()/stop() -- тонкая обёртка
потоком -- тот же контракт, что у остальных пяти демонов.

Ключевой инвариант: сетевая недостижимость сервера лицензий САМА ПО СЕБЕ
никогда не тождественна отзыву -- демон не должен ронять продакшн клиента
при обычном сетевом сбое, только по ЯВНОМУ REVOKED от сервера."""

from __future__ import annotations

import time

from iki.license import REVOKED, UNREACHABLE, VALID, LicenseStatus
from iki.license_daemon import LicenseDaemon


def _fixed_clock(box):
    return lambda: box[0]


def test_run_once_valid_status_does_not_call_on_revoked():
    calls = []
    d = LicenseDaemon(license_key="k1", check_fn=lambda k: LicenseStatus(state=VALID),
                      on_revoked=lambda s: calls.append(s))
    status = d.run_once()
    assert status.state == VALID
    assert calls == []


def test_run_once_revoked_calls_on_revoked_with_status():
    calls = []
    d = LicenseDaemon(license_key="k1",
                      check_fn=lambda k: LicenseStatus(state=REVOKED, reason="оплата просрочена"),
                      on_revoked=lambda s: calls.append(s))
    status = d.run_once()
    assert status.state == REVOKED
    assert len(calls) == 1
    assert calls[0].reason == "оплата просрочена"


def test_run_once_unreachable_never_calls_on_revoked():
    """Ключевой инвариант: недостижимость сервера -- не отзыв."""
    calls = []
    d = LicenseDaemon(license_key="k1", check_fn=lambda k: LicenseStatus(state=UNREACHABLE),
                      on_revoked=lambda s: calls.append(s))
    for _ in range(10):
        d.run_once()
    assert calls == []


def test_default_never_warns_on_unreachable():
    """max_unreachable_before_warn=0 по умолчанию -- сетевой сбой сам по себе
    никогда не событие, даже после многих подряд неудачных проверок."""
    calls = []
    d = LicenseDaemon(license_key="k1", check_fn=lambda k: LicenseStatus(state=UNREACHABLE),
                      on_unreachable=lambda n: calls.append(n))
    for _ in range(50):
        d.run_once()
    assert calls == []


def test_unreachable_warn_threshold_when_configured():
    calls = []
    d = LicenseDaemon(license_key="k1", check_fn=lambda k: LicenseStatus(state=UNREACHABLE),
                      max_unreachable_before_warn=3,
                      on_unreachable=lambda n: calls.append(n))
    d.run_once(); d.run_once()
    assert calls == []          # ещё не дошли до порога
    d.run_once()
    assert calls == [3]


def test_valid_resets_counter_so_later_unreachable_needs_full_streak_again():
    # UNREACHABLE,UNREACHABLE -> порог 2 достигнут (warn(2)); VALID сбрасывает
    # счётчик; следующий одиночный UNREACHABLE -- уже НЕ повторный warn,
    # порог нужно набирать заново, а не продолжать со старого счёта
    states = [UNREACHABLE, UNREACHABLE, VALID, UNREACHABLE]
    box = [0]
    def check(k):
        s = states[box[0]]; box[0] += 1
        return LicenseStatus(state=s)
    calls = []
    d = LicenseDaemon(license_key="k1", check_fn=check, max_unreachable_before_warn=2,
                      on_unreachable=lambda n: calls.append(n))
    for _ in range(4):
        d.run_once()
    assert calls == [2]   # ровно один warn -- на 2-м подряд UNREACHABLE, до сброса VALID'ом


def test_check_fn_exception_treated_as_unreachable_not_crash():
    def boom(k):
        raise RuntimeError("сеть недоступна")
    d = LicenseDaemon(license_key="k1", check_fn=boom)
    status = d.run_once()
    assert status.state == UNREACHABLE
    assert "ошибка проверки" in status.reason


def test_no_check_fn_uses_honest_default():
    d = LicenseDaemon(license_key="k1")
    status = d.run_once()
    assert status.state == UNREACHABLE


def test_last_status_is_tracked():
    d = LicenseDaemon(license_key="k1", check_fn=lambda k: LicenseStatus(state=VALID))
    assert d.last_status is None
    d.run_once()
    assert d.last_status.state == VALID


def test_checked_at_uses_injected_clock():
    box = [1000.0]
    d = LicenseDaemon(license_key="k1", check_fn=lambda k: LicenseStatus(state=VALID),
                      clock=_fixed_clock(box))
    status = d.run_once()
    assert status.checked_at == 1000.0


def test_start_stop_thread_runs_and_terminates_cleanly():
    calls = []
    d = LicenseDaemon(license_key="k1", check_fn=lambda k: LicenseStatus(state=VALID),
                      on_revoked=lambda s: calls.append(s))
    d.start(wake_interval=0.05)
    time.sleep(0.3)
    d.stop(timeout=2.0)
    assert d._thread is None
    assert d.last_status is not None   # реально проверило хотя бы раз за время жизни потока
