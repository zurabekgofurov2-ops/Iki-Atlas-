# -*- coding: utf-8 -*-
"""Проверка лицензии (iki/license.py) -- три состояния, не два."""

from __future__ import annotations

from iki.license import REVOKED, UNREACHABLE, VALID, LicenseStatus, no_transport_checker


def test_no_transport_checker_is_honest_unreachable():
    """Сервера лицензий физически не существует -- заглушка честно отвечает
    "недостижим", не выдумывает "лицензия действует"."""
    status = no_transport_checker("any-key")
    assert status.state == UNREACHABLE
    assert "не настроен" in status.reason


def test_license_status_to_dict_shape():
    s = LicenseStatus(state=VALID, reason="ok", checked_at=123.0)
    assert s.to_dict() == {"state": "valid", "reason": "ok", "checked_at": 123.0}


def test_three_states_are_distinct_strings():
    assert len({VALID, REVOKED, UNREACHABLE}) == 3
