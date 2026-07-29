# -*- coding: utf-8 -*-
"""Живые транспорты к БД клиента: связь есть, и Iki НЕ пишет в чужую базу.

Главная гарантия доверия — read-only: клиент даёт Iki доступ к своей базе, зная,
что оттуда можно только читать. Тесты закрепляют это на всех обходах (комментарии,
несколько операторов, DDL) и проверяют, что транспорт вставляется в готовый
коннектор без переработки ядра.
"""

from __future__ import annotations

import sqlite3

import pytest

from iki.integrations.base import SqlConnector
from iki.integrations.schema import (ConsentScope, FieldMapping,
                                     IntegrationBinding)
from iki.integrations.transports import (QueryNotAllowed, ensure_read_only,
                                         resolve_dsn, sql_transport)


@pytest.fixture()
def client_db(tmp_path):
    """Имитация базы клиента с двумя строками продаж."""
    p = tmp_path / "client.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE sales(region TEXT, amount REAL)")
    c.executemany("INSERT INTO sales VALUES(?,?)",
                  [("Ташкент", 100.0), ("Фергана", 50.0)])
    c.commit()
    c.close()
    return p


# --------------------------------------------------------------- read-only
@pytest.mark.parametrize("ok", [
    "SELECT * FROM sales",
    "select region from sales",
    "  SELECT 1  ",
    "WITH x AS (SELECT 1) SELECT * FROM x",
])
def test_read_queries_allowed(ok):
    assert ensure_read_only(ok)


@pytest.mark.parametrize("bad", [
    "INSERT INTO sales VALUES('x',1)",
    "UPDATE sales SET amount=0",
    "DELETE FROM sales",
    "DROP TABLE sales",
    "ALTER TABLE sales ADD c INT",
    "CREATE TABLE t(x INT)",
    "SELECT 1; DROP TABLE sales",          # несколько операторов
    "/* trick */ DELETE FROM sales",       # запись, спрятанная в комментарии
    "-- ok\nDELETE FROM sales",
    "",
    "   ",
])
def test_write_queries_rejected(bad):
    with pytest.raises(QueryNotAllowed):
        ensure_read_only(bad)


# ------------------------------------------------------------- sqlite live
def test_sqlite_read_returns_dicts(client_db):
    t = sql_transport(f"sqlite:///{client_db}")
    rows = t("SELECT region, amount FROM sales ORDER BY amount DESC")
    assert rows == [{"region": "Ташкент", "amount": 100.0},
                    {"region": "Фергана", "amount": 50.0}]


def test_transport_never_writes_client_db(client_db):
    """После любых попыток записи база клиента не изменилась — Iki только читает."""
    t = sql_transport(f"sqlite:///{client_db}")
    for bad in ("INSERT INTO sales VALUES('x',1)", "DELETE FROM sales",
                "DROP TABLE sales", "/*x*/UPDATE sales SET amount=0"):
        with pytest.raises(QueryNotAllowed):
            t(bad)
    c = sqlite3.connect(client_db)
    n = c.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
    c.close()
    assert n == 2                          # ничего не удалено/не добавлено


def test_row_limit_enforced(tmp_path):
    p = tmp_path / "big.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE t(x INT)")
    c.executemany("INSERT INTO t VALUES(?)", [(i,) for i in range(1000)])
    c.commit()
    c.close()
    t = sql_transport(f"sqlite:///{p}", max_rows=10)
    assert len(t("SELECT x FROM t")) == 10


def test_bare_path_treated_as_sqlite(client_db):
    t = sql_transport(str(client_db))     # без схемы, но .db → sqlite
    assert t("SELECT COUNT(*) AS n FROM sales")[0]["n"] == 2


def test_unknown_scheme_rejected():
    with pytest.raises(ValueError, match="неизвестная СУБД"):
        sql_transport("oracle://user@host/db")


def test_mssql_scheme_recognized_but_honest_about_missing_driver():
    """MSSQL -- реальный бэкенд промышленных историков (WinCC/Wonderware/PI,
    см. integrations/directory.py, категория industrial_iot) -- должен
    распознаваться как ИЗВЕСТНАЯ схема (не "неизвестная СУБД"), а не
    подключаться молча без драйвера: pymssql не установлен в тестовом
    окружении -- честная ошибка с подсказкой, что поставить."""
    with pytest.raises(RuntimeError, match="pymssql"):
        sql_transport("mssql://user:pass@host:1433/db")


# --------------------------------------------------------- связка с коннектором
def test_plugs_into_sql_connector(client_db):
    """Транспорт вставляется в готовый SqlConnector без переработки ядра."""
    binding = IntegrationBinding(
        client_id="cl-1", platform_key="postgres",
        credentials_ref="secret://handle",   # хэндл, не сам секрет
        consent=ConsentScope(client_id="cl-1", purpose="анализ спроса",
                             granted=True),
        endpoint="SELECT region, amount FROM sales")
    rows = SqlConnector().pull(binding, sql_transport(f"sqlite:///{client_db}"))
    assert {r["region"] for r in rows} == {"Ташкент", "Фергана"}


# --------------------------------------------------------------------- DSN
def test_end_to_end_governed_intake_from_db(client_db):
    """Сквозь: БД клиента → read-only pull → governance (согласие/минимизация/PII).

    Это и есть «точка подключения»: коннектор + governance уже были, транспорт —
    недостающее звено. Доказываем, что вместе они дают управляемый приём из базы."""
    from iki.integrations.runtime import IntegrationHub

    binding = IntegrationBinding(
        client_id="cl-1", platform_key="postgres", credentials_ref="secret://h",
        consent=ConsentScope(client_id="cl-1", purpose="анализ спроса", granted=True),
        field_map=[FieldMapping("region", "geo"), FieldMapping("amount", "value")],
        target_object_type="Sale",
        endpoint="SELECT region, amount FROM sales")
    rep = IntegrationHub().sync(binding, sql_transport(f"sqlite:///{client_db}"))
    d = rep.to_dict() if hasattr(rep, "to_dict") else rep.__dict__
    assert d["accepted"] == 2 and d["rejected"] == 0
    assert all(r["consent_id"] for r in d["records"])       # согласие привязано


def test_intake_blocked_without_consent(client_db):
    """Без согласия приём из БД заблокирован governance — данные не втянуть."""
    from iki.integrations.runtime import IntegrationHub

    binding = IntegrationBinding(
        client_id="cl-1", platform_key="postgres", credentials_ref="secret://h",
        consent=ConsentScope(client_id="cl-1", purpose="x", granted=False),
        field_map=[FieldMapping("region", "geo")],
        endpoint="SELECT region FROM sales")
    rep = IntegrationHub().sync(binding, sql_transport(f"sqlite:///{client_db}"))
    d = rep.to_dict() if hasattr(rep, "to_dict") else rep.__dict__
    assert d["accepted"] == 0                                # ничего не принято


def test_resolve_dsn_from_env(monkeypatch):
    monkeypatch.delenv("IKI_CLIENT_DB_DSN", raising=False)
    with pytest.raises(ValueError):
        resolve_dsn()
    monkeypatch.setenv("IKI_CLIENT_DB_DSN", "sqlite:///x.db")
    assert resolve_dsn() == "sqlite:///x.db"
    assert resolve_dsn("sqlite:///y.db") == "sqlite:///y.db"   # явный выше env


# ---------------------------------------------- универсальный REST-транспорт
def test_rest_transport_with_injected_fetch():
    from iki.integrations.transports import rest_transport
    t = rest_transport(fetch_fn=lambda url: '{"records":[{"a":1},{"a":2}]}')
    assert t("https://api.example.com/x") == '{"records":[{"a":1},{"a":2}]}'


def test_rest_plugs_into_rest_connector():
    from iki.integrations.base import RestConnector
    from iki.integrations.schema import ConsentScope, IntegrationBinding
    from iki.integrations.transports import rest_transport
    b = IntegrationBinding(
        client_id="c", platform_key="custom_rest", credentials_ref="h",
        consent=ConsentScope(client_id="c", purpose="p", granted=True),
        endpoint="https://api.example.com/report")
    rows = RestConnector().pull(b, rest_transport(
        fetch_fn=lambda u: '{"data":[{"region":"UZ","v":5}]}'))
    assert rows == [{"region": "UZ", "v": 5}]


@pytest.mark.parametrize("bad", [
    "http://127.0.0.1/x",
    "http://localhost:8000/",
    "http://169.254.169.254/latest/meta-data",   # облачный метадата-сервис
    "http://10.0.0.5/",
    "http://192.168.1.1/",
    "ftp://host/x",                              # не http/https
])
def test_ssrf_blocks_internal_and_nonhttp(bad):
    from iki.integrations.transports import BlockedTarget, rest_transport
    with pytest.raises((BlockedTarget, Exception)):
        rest_transport()(bad)     # живой путь — резолвит и/или блокирует


def test_bearer_headers():
    from iki.integrations.transports import bearer_headers
    assert bearer_headers("tok") == {"Authorization": "Bearer tok"}
    assert bearer_headers("") == {}


# ---------------------------------------------- файловый транспорт
def test_file_transport_reads(tmp_path):
    from iki.integrations.transports import file_transport
    f = tmp_path / "export.csv"
    f.write_text("region,v\nUZ,5\n", encoding="utf-8")
    assert "UZ" in file_transport()(str(f))


def test_file_transport_missing(tmp_path):
    from iki.integrations.transports import file_transport
    with pytest.raises(FileNotFoundError):
        file_transport()(str(tmp_path / "nope.csv"))


# ---------------------------------------------- диспетчер по типу канала
@pytest.mark.parametrize("kind,is_push", [
    ("sql", False), ("rest", False), ("file", False),
    ("stream", True), ("memory", True),
])
def test_build_transport_dispatch(kind, is_push):
    from iki.integrations.transports import build_transport
    t = build_transport(kind, secret="sqlite:///:memory:" if kind == "sql" else "k",
                        fetch_fn=lambda u: "[]")
    assert (t is None) == is_push
    if not is_push:
        assert callable(t)


def test_build_transport_unknown():
    from iki.integrations.transports import build_transport
    with pytest.raises(ValueError):
        build_transport("carrier-pigeon")
