"""Хранилище активов/поставщиков клиента для предиктивного обслуживания и
устойчивости цепочек (``iki.industry.predict``) — за флагом ``IKI_INDUSTRY``.

Сам движок риска (``failure_risk``/``supplier_drift``/``resilience`` в
``iki/industry/predict.py``) — чистые функции без хранилища, портированы из
канона как есть. Этого модуля в каноне нет: там риск считался по данным,
переданным вызывающим кодом напрямую (интеграционные тесты). Для реального
кабинета нужна persistent-запись собственных активов/поставщиков клиента —
тот же NDJSON-стиль, что ``partners.py``/``api/users.py``."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config
from .industry.model import Asset, Supplier


def _asset_from_dict(d: Dict[str, Any]) -> Asset:
    return Asset(asset_id=d["asset_id"], asset_type=d.get("asset_type", "machine"),
                temp=d.get("temp"), vibration=d.get("vibration"), hours=d.get("hours"),
                error_rate=d.get("error_rate"), rated_hours=d.get("rated_hours", 40000.0),
                label=d.get("label", ""))


def _supplier_from_dict(d: Dict[str, Any]) -> Supplier:
    return Supplier(supplier_id=d["supplier_id"],
                    lead_times=list(d.get("lead_times", [])),
                    defect_rates=list(d.get("defect_rates", [])),
                    label=d.get("label", ""))


class IndustryStore:
    """Append-only NDJSON реестр активов и поставщиков клиента (два журнала,
    один каталог) -- переигрывается в память при загрузке, как остальные
    стораджи платформы. Обновление актива/поставщика = новая запись с тем же
    id (последняя по журналу побеждает) -- проще инвалидации, тот же ход, что
    у остального аппенд-онли хранилищ платформы (см. ``api/users.py``)."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else (config.data_dir() / "industry")
        self._assets_path = self.root / "assets.ndjson"
        self._suppliers_path = self.root / "suppliers.ndjson"
        self._assets: Dict[str, Asset] = {}
        self._suppliers: Dict[str, Supplier] = {}
        #: ПОЛНАЯ история снимков телеметрии на asset_id, в ХРОНОЛОГИЧЕСКОМ
        #: порядке -- журнал append-only, порядок строк файла УЖЕ хронологичен,
        #: отдельная метка времени не нужна (см. iki.industry.predict.asset_drift)
        self._asset_history: Dict[str, List[Asset]] = {}
        self._load()

    def _load(self) -> None:
        if self._assets_path.exists():
            with self._assets_path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    a = _asset_from_dict(d)
                    self._assets[d["asset_id"]] = a
                    self._asset_history.setdefault(d["asset_id"], []).append(a)
        if self._suppliers_path.exists():
            with self._suppliers_path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    self._suppliers[d["supplier_id"]] = _supplier_from_dict(d)

    def _append(self, path: Path, obj: Dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")

    def upsert_asset(self, asset_id: str, asset_type: str = "machine",
                     temp: Optional[float] = None, vibration: Optional[float] = None,
                     hours: Optional[float] = None, error_rate: Optional[float] = None,
                     rated_hours: float = 40000.0, label: str = "") -> Asset:
        a = Asset(asset_id=asset_id or uuid.uuid4().hex[:10], asset_type=asset_type,
                 temp=temp, vibration=vibration, hours=hours, error_rate=error_rate,
                 rated_hours=rated_hours, label=label)
        self._append(self._assets_path, a.to_dict())
        self._assets[a.asset_id] = a
        self._asset_history.setdefault(a.asset_id, []).append(a)
        return a

    def upsert_supplier(self, supplier_id: str, lead_times: Optional[List[float]] = None,
                        defect_rates: Optional[List[float]] = None,
                        label: str = "") -> Supplier:
        s = Supplier(supplier_id=supplier_id or uuid.uuid4().hex[:10],
                    lead_times=list(lead_times or []),
                    defect_rates=list(defect_rates or []), label=label)
        self._append(self._suppliers_path, s.to_dict())
        self._suppliers[s.supplier_id] = s
        return s

    def all_assets(self) -> List[Asset]:
        return list(self._assets.values())

    def all_suppliers(self) -> List[Supplier]:
        return list(self._suppliers.values())

    def asset_history(self, asset_id: str) -> List[Asset]:
        """ВСЯ история снимков телеметрии актива в хронологическом порядке —
        для детекта тренда (см. ``iki.industry.predict.asset_drift``), не
        только последний снимок (см. ``all_assets``)."""
        return list(self._asset_history.get(asset_id, []))

    def all_asset_history(self) -> Dict[str, List[Asset]]:
        return {aid: list(hist) for aid, hist in self._asset_history.items()}

    def sync_from_ingest(self, records: List[Dict[str, Any]], integration_store: Any
                         ) -> Dict[str, int]:
        """Автоматически подтянуть активы/поставщиков из леджера приёма
        интеграций (см. iki.integrations) -- вместо ТОЛЬКО ручного ввода
        формой (см. модульный docstring). Ничего не гадаем: биндинг должен
        явно нести ``target_object_type`` "industry_asset"/"industry_supplier"
        (клиент/интегратор сам так его пометил при подключении), а поля —
        явно смаплены при подключении источника (та же дисциплина минимизации
        данных, что и во всём остальном приёме). Записи без такой пометки
        игнорируются -- честно, не пытаемся угадать, что перед нами.

        ``integration_store`` — :class:`iki.integrations.store.IntegrationStore`
        (не импортируется на уровне модуля, чтобы industry_store.py не тянул
        весь слой интеграций без необходимости)."""
        assets_updated = 0
        supplier_series: Dict[str, Dict[str, Any]] = {}
        binding_target_cache: Dict[str, str] = {}

        def _target_for(binding_id: str) -> str:
            if binding_id not in binding_target_cache:
                rec = integration_store.get_binding(binding_id)
                binding_target_cache[binding_id] = (rec or {}).get("target_object_type", "")
            return binding_target_cache[binding_id]

        for r in records:
            if not isinstance(r, dict):
                continue
            props = r.get("props")
            if not isinstance(props, dict):
                continue
            target = _target_for(r.get("binding_id", ""))
            if target == "industry_asset" and props.get("asset_id"):
                self.upsert_asset(
                    asset_id=str(props["asset_id"]), asset_type=props.get("asset_type", "machine"),
                    temp=props.get("temp"), vibration=props.get("vibration"),
                    hours=props.get("hours"), error_rate=props.get("error_rate"),
                    rated_hours=props.get("rated_hours", 40000.0), label=props.get("label", ""))
                assets_updated += 1
            elif target == "industry_supplier" and props.get("supplier_id"):
                sid = str(props["supplier_id"])
                series = supplier_series.setdefault(
                    sid, {"lead_times": [], "defect_rates": [], "label": props.get("label", "")})
                if props.get("lead_time") is not None:
                    series["lead_times"].append(props["lead_time"])
                if props.get("defect_rate") is not None:
                    series["defect_rates"].append(props["defect_rate"])

        suppliers_updated = 0
        for sid, series in supplier_series.items():
            self.upsert_supplier(supplier_id=sid, lead_times=series["lead_times"],
                                 defect_rates=series["defect_rates"], label=series["label"])
            suppliers_updated += 1
        return {"assets_updated": assets_updated, "suppliers_updated": suppliers_updated}


__all__ = ["IndustryStore"]
