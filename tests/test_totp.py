# -*- coding: utf-8 -*-
"""TOTP (iki/api/totp.py) — единственный метод входа в платформу. RFC 6238,
stdlib-only. Код меняется каждые 30 секунд (не 5 -- человек физически не
успевает прочитать и ввести код за 5 секунд, см. модульный docstring)."""

from __future__ import annotations

from iki.api.totp import (DEFAULT_PERIOD, current_code, generate_secret,
                          seconds_remaining, verify_code)


def test_generate_secret_produces_valid_base32_of_reasonable_length():
    s = generate_secret()
    assert len(s) >= 28   # 20 байт -> 32 base32-символа (без паддинга)
    assert all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567" for c in s)


def test_generate_secret_is_random_each_time():
    assert generate_secret() != generate_secret()


def test_current_code_is_six_digits():
    code = current_code(generate_secret(), at=1_000_000.0)
    assert len(code) == 6
    assert code.isdigit()


def test_current_code_deterministic_for_same_secret_and_time():
    secret = generate_secret()
    assert current_code(secret, at=1_000_000.0) == current_code(secret, at=1_000_000.0)


def test_current_code_changes_across_period_boundary():
    secret = generate_secret()
    c1 = current_code(secret, at=1_000_000.0)          # период N
    c2 = current_code(secret, at=1_000_000.0 + 30.0)   # период N+1
    assert c1 != c2


def test_current_code_stable_within_same_period():
    secret = generate_secret()
    c1 = current_code(secret, at=1_000_000.0)
    c2 = current_code(secret, at=1_000_000.5)   # та же 30-секундная корзина
    assert c1 == c2


def test_verify_code_accepts_current_code():
    secret = generate_secret()
    code = current_code(secret, at=1_000_000.0)
    assert verify_code(secret, code, at=1_000_000.0) is True


def test_verify_code_rejects_wrong_code():
    secret = generate_secret()
    assert verify_code(secret, "000000", at=1_000_000.0) is False


def test_verify_code_rejects_empty_code_or_secret():
    secret = generate_secret()
    assert verify_code(secret, "", at=1_000_000.0) is False
    assert verify_code("", "123456", at=1_000_000.0) is False


def test_verify_code_accepts_adjacent_period_within_window():
    """Допуск на рассинхронизацию часов: код из СОСЕДНЕГО периода тоже
    принимается (window=1 по умолчанию) -- иначе платформа ловила бы честных
    пользователей на дребезге границы периода."""
    secret = generate_secret()
    code_prev_period = current_code(secret, at=1_000_000.0)
    assert verify_code(secret, code_prev_period, at=1_000_000.0 + 30.0) is True


def test_verify_code_rejects_far_outside_window():
    secret = generate_secret()
    old_code = current_code(secret, at=1_000_000.0)
    assert verify_code(secret, old_code, at=1_000_000.0 + 300.0) is False


def test_verify_code_respects_custom_window():
    secret = generate_secret()
    code = current_code(secret, at=1_000_000.0)
    assert verify_code(secret, code, at=1_000_000.0 + 30.0, window=0) is False


def test_seconds_remaining_within_period_bounds():
    r = seconds_remaining(at=1_000_000.0)
    assert 0 < r <= DEFAULT_PERIOD


def test_seconds_remaining_near_boundary():
    aligned = (1_000_000.0 // DEFAULT_PERIOD) * DEFAULT_PERIOD   # начало периода
    r = seconds_remaining(at=aligned + 29.9)
    assert 0 < r <= 0.2


def test_different_secrets_produce_different_codes():
    at = 1_000_000.0
    c1 = current_code(generate_secret(), at=at)
    c2 = current_code(generate_secret(), at=at)
    # теоретически могут совпасть (1 из миллиона), но статистически надёжно нет
    assert c1 != c2
