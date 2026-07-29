# -*- coding: utf-8 -*-
"""Фаза F (глубина внутренних данных): активы/поставщики industry_store.py
могут наполняться из реального леджера приёма интеграций (iki.integrations),
не только ручным вводом формой -- если биндинг явно помечен target_object_type
"industry_asset"/"industry_supplier". Ничего не гадаем: без пометки записи
игнорируются."""

from __future__ import annotations

from iki.industry_store import IndustryStore
from iki.integrations.schema import ConsentScope, IntegrationBinding
from iki.integrations.store import IntegrationStore


def _binding(target_object_type, platform_key="custom_rest"):
    return IntegrationBinding(
        client_id="c1", platform_key=platform_key, credentials_ref="",
        consent=ConsentScope(client_id="c1", purpose="p", granted=True),
        target_object_type=target_object_type)


def test_asset_record_populates_industry_store(tmp_path):
    ints = IntegrationStore(root=tmp_path)
    b = _binding("industry_asset")
    ints.put_binding(b)
    industry = IndustryStore(root=tmp_path)

    records = [{"binding_id": b.binding_id,
               "props": {"asset_id": "gin-01", "temp": 88.0, "vibration": 6.5,
                        "hours": 30000, "label": "Джин №1"}}]
    result = industry.sync_from_ingest(records, ints)
    assert result == {"assets_updated": 1, "suppliers_updated": 0}
    assets = industry.all_assets()
    assert len(assets) == 1 and assets[0].asset_id == "gin-01" and assets[0].temp == 88.0


def test_supplier_records_aggregate_into_series(tmp_path):
    """Несколько строк одного supplier_id (наблюдения во времени) должны
    собраться в РЯДЫ (lead_times/defect_rates), а не перезаписать друг друга."""
    ints = IntegrationStore(root=tmp_path)
    b = _binding("industry_supplier")
    ints.put_binding(b)
    industry = IndustryStore(root=tmp_path)

    records = [
        {"binding_id": b.binding_id, "props": {"supplier_id": "sup-01", "lead_time": 5, "defect_rate": 0.01}},
        {"binding_id": b.binding_id, "props": {"supplier_id": "sup-01", "lead_time": 9, "defect_rate": 0.05}},
        {"binding_id": b.binding_id, "props": {"supplier_id": "sup-01", "lead_time": 11, "defect_rate": 0.06}},
    ]
    result = industry.sync_from_ingest(records, ints)
    assert result == {"assets_updated": 0, "suppliers_updated": 1}
    suppliers = industry.all_suppliers()
    assert len(suppliers) == 1
    assert suppliers[0].lead_times == [5, 9, 11]
    assert suppliers[0].defect_rates == [0.01, 0.05, 0.06]


def test_records_without_target_object_type_are_ignored(tmp_path):
    """Биндинг без явной пометки target_object_type -- честно НЕ подхватывается,
    даже если поля называются asset_id/supplier_id (не гадаем)."""
    ints = IntegrationStore(root=tmp_path)
    b = _binding("")   # не помечен
    ints.put_binding(b)
    industry = IndustryStore(root=tmp_path)

    records = [{"binding_id": b.binding_id, "props": {"asset_id": "gin-01", "temp": 88.0}}]
    result = industry.sync_from_ingest(records, ints)
    assert result == {"assets_updated": 0, "suppliers_updated": 0}
    assert industry.all_assets() == []


def test_unknown_binding_id_does_not_crash(tmp_path):
    ints = IntegrationStore(root=tmp_path)
    industry = IndustryStore(root=tmp_path)
    records = [{"binding_id": "нет-такого", "props": {"asset_id": "x"}}]
    result = industry.sync_from_ingest(records, ints)
    assert result == {"assets_updated": 0, "suppliers_updated": 0}


def test_missing_id_field_is_skipped_not_erroring(tmp_path):
    ints = IntegrationStore(root=tmp_path)
    b = _binding("industry_asset")
    ints.put_binding(b)
    industry = IndustryStore(root=tmp_path)
    records = [{"binding_id": b.binding_id, "props": {"temp": 88.0}}]   # нет asset_id
    result = industry.sync_from_ingest(records, ints)
    assert result == {"assets_updated": 0, "suppliers_updated": 0}


def test_reupsert_same_asset_id_updates_not_duplicates(tmp_path):
    ints = IntegrationStore(root=tmp_path)
    b = _binding("industry_asset")
    ints.put_binding(b)
    industry = IndustryStore(root=tmp_path)
    records = [{"binding_id": b.binding_id, "props": {"asset_id": "gin-01", "temp": 80.0}},
              {"binding_id": b.binding_id, "props": {"asset_id": "gin-01", "temp": 95.0}}]
    industry.sync_from_ingest(records, ints)
    assets = industry.all_assets()
    assert len(assets) == 1 and assets[0].temp == 95.0   # последняя запись побеждает
    # но ИСТОРИЯ обоих снимков не теряется -- нужна для детекта тренда
    hist = industry.asset_history("gin-01")
    assert [a.temp for a in hist] == [80.0, 95.0]


# ---------------------------------------------------------- история снимков (тренд)
def test_asset_history_empty_for_unknown_asset(tmp_path):
    industry = IndustryStore(root=tmp_path)
    assert industry.asset_history("does-not-exist") == []


def test_asset_history_accumulates_across_manual_upserts(tmp_path):
    industry = IndustryStore(root=tmp_path)
    industry.upsert_asset("gin-01", temp=80.0)
    industry.upsert_asset("gin-01", temp=85.0)
    industry.upsert_asset("gin-01", temp=90.0)
    hist = industry.asset_history("gin-01")
    assert [a.temp for a in hist] == [80.0, 85.0, 90.0]
    assert industry.all_assets()[0].temp == 90.0   # текущий снимок -- последний


def test_asset_history_survives_reload_from_disk(tmp_path):
    industry = IndustryStore(root=tmp_path)
    industry.upsert_asset("gin-01", temp=80.0)
    industry.upsert_asset("gin-01", temp=95.0)
    reloaded = IndustryStore(root=tmp_path)   # новый инстанс -- переигрывает журнал с диска
    hist = reloaded.asset_history("gin-01")
    assert [a.temp for a in hist] == [80.0, 95.0]


def test_all_asset_history_groups_by_asset_id(tmp_path):
    industry = IndustryStore(root=tmp_path)
    industry.upsert_asset("a1", temp=80.0)
    industry.upsert_asset("a2", temp=20.0)
    industry.upsert_asset("a1", temp=85.0)
    all_hist = industry.all_asset_history()
    assert [a.temp for a in all_hist["a1"]] == [80.0, 85.0]
    assert [a.temp for a in all_hist["a2"]] == [20.0]
