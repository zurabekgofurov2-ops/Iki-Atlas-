# -*- coding: utf-8 -*-
"""Реестр имён кабинета (``iki.api.users.UserStore``) — НЕ гейт доступа (тот
единственный — TOTP-код, см. test_web_access.py), а роспись "кто есть кто"
для журнала аудита. Раньше здесь были личные учётки с паролем и ролью
(второй, параллельный общему токену способ входа) — оба заменены на
единственный метод: код один на всех, имя нужно только для атрибуции
действий, без пароля.
"""

from __future__ import annotations

import pytest


def test_create_registers_a_name(tmp_path):
    from iki.api.users import UserStore
    store = UserStore(root=tmp_path)
    u = store.create("А. Каримов")
    assert u.display_name == "А. Каримов"
    assert u.last_login is None
    assert "password" not in u.to_public_dict()
    assert "role" not in u.to_public_dict()


def test_create_same_name_returns_same_identity_not_duplicate(tmp_path):
    from iki.api.users import UserStore
    store = UserStore(root=tmp_path)
    u1 = store.create("Иван")
    u2 = store.create("иван")          # регистр не важен -- тот же человек
    assert u1.user_id == u2.user_id
    assert len(store.all()) == 1


def test_create_empty_name_rejected(tmp_path):
    from iki.api.users import UserStore
    store = UserStore(root=tmp_path)
    with pytest.raises(ValueError):
        store.create("   ")


def test_by_name_case_insensitive_lookup(tmp_path):
    from iki.api.users import UserStore
    store = UserStore(root=tmp_path)
    store.create("Гулноза")
    assert store.by_name("гулноза") is not None
    assert store.by_name("ГУЛНОЗА") is not None
    assert store.by_name("Никто") is None


def test_login_creates_unknown_name_and_records_login(tmp_path):
    from iki.api.users import UserStore
    store = UserStore(root=tmp_path)
    u = store.login("Новый Сотрудник", now=1000.0)
    assert u.last_login == 1000.0
    assert store.by_name("Новый Сотрудник") is not None


def test_login_reuses_existing_identity_and_updates_last_login(tmp_path):
    from iki.api.users import UserStore
    store = UserStore(root=tmp_path)
    u1 = store.login("Иван", now=1000.0)
    u2 = store.login("Иван", now=2000.0)
    assert u1.user_id == u2.user_id
    assert store.get(u1.user_id).last_login == 2000.0


def test_user_store_survives_reload(tmp_path):
    from iki.api.users import UserStore
    s1 = UserStore(root=tmp_path)
    s1.login("Д. Юсупова", now=1000.0)
    s2 = UserStore(root=tmp_path)      # переоткрытие -- переигрывает NDJSON-леджер
    u = s2.by_name("Д. Юсупова")
    assert u is not None
    assert u.last_login == 1000.0


def test_is_empty_reflects_store_state(tmp_path):
    from iki.api.users import UserStore
    store = UserStore(root=tmp_path)
    assert store.is_empty() is True
    store.create("Кто-то")
    assert store.is_empty() is False


def test_all_sorted_by_creation_time(tmp_path):
    from iki.api.users import UserStore
    store = UserStore(root=tmp_path)
    store.login("Первый", now=1000.0)
    store.login("Второй", now=2000.0)
    names = [u.display_name for u in store.all()]
    assert names == ["Первый", "Второй"]
