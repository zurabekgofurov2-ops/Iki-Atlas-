"""Леджер решений: append-only NDJSON-хранилище прогнозов, фактов и решений.

Хранится в :func:`iki.config.decisions_dir` — рядом с библиотекой популяций и,
как она, ДОЛГОВЕЧНО (в отличие от отчётов с TTL 48 ч). ``purge_expired`` этот
каталог не трогает.

Три параллельных журнала на географию:

* ``{GEO}.forecasts.ndjson`` — снимки прогнозов (``ForecastRecord``);
* ``{GEO}.outcomes.ndjson``  — фактические исходы (``OutcomeRecord``);
* ``{GEO}.decisions.ndjson`` — объекты ``Decision`` (представление продукта).

Записи append-only и идемпотентны по ключу (``prediction_id`` для прогнозов),
поэтому двойной путь записи (пайплайн + зеркало жизненного цикла) безопасен.
:meth:`load_pairs` детерминированно джойнит прогнозы с фактами по
``prediction_id`` — это вход калибровки на реальных исходах (Фаза 3).

Всё чистый stdlib, без сети — офлайн-инвариант сохранён.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .. import config
from .model import (Decision, ForecastRecord, OutcomeRecord, scenario_hash)


class DecisionStore:
    """Персистентный леджер прогнозов/фактов/решений по географиям."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.decisions_dir()

    # -- пути -------------------------------------------------------------
    def _forecasts_path(self, geo: str) -> Path:
        return self.root / f"{geo.upper()}.forecasts.ndjson"

    def _outcomes_path(self, geo: str) -> Path:
        return self.root / f"{geo.upper()}.outcomes.ndjson"

    def _decisions_path(self, geo: str) -> Path:
        return self.root / f"{geo.upper()}.decisions.ndjson"

    # -- низкоуровневые операции -----------------------------------------
    @staticmethod
    def _read_ndjson(path: Path) -> List[Dict[str, Any]]:
        if not path.exists():
            return []
        out: List[Dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue  # битую строку пропускаем, журнал не рушим
        return out

    def _append_line(self, path: Path, obj: Dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    # -- прогнозы ---------------------------------------------------------
    def has_forecast(self, geo: str, prediction_id: str) -> bool:
        return any(r.get("prediction_id") == prediction_id
                   for r in self._read_ndjson(self._forecasts_path(geo)))

    def append_forecast(self, record: ForecastRecord) -> str:
        """Записать прогноз (идемпотентно по ``prediction_id``). Вернуть id."""
        pid = record.prediction_id or record.compute_id()
        record.prediction_id = pid
        if not self.has_forecast(record.geo, pid):
            self._append_line(self._forecasts_path(record.geo), record.to_dict())
        return pid

    def load_forecasts(self, geo: str) -> List[ForecastRecord]:
        return [ForecastRecord.from_dict(r)
                for r in self._read_ndjson(self._forecasts_path(geo))]

    def find_forecast(self, geo: str,
                      prediction_id: str) -> Optional[ForecastRecord]:
        for r in self._read_ndjson(self._forecasts_path(geo)):
            if r.get("prediction_id") == prediction_id:
                return ForecastRecord.from_dict(r)
        return None

    # -- факты ------------------------------------------------------------
    def append_outcome(self, geo: str, record: OutcomeRecord) -> None:
        """Записать фактический исход. Если известен парный прогноз — заполнить
        производные поля ошибки (``error``/``abs_pct_error``/``in_interval``)."""
        fc = self.find_forecast(geo, record.prediction_id)
        if fc is not None:
            predicted = (fc.equilibrium_yes_rate
                         if fc.equilibrium_yes_rate is not None
                         else fc.base_yes_rate)
            record.error = round(record.actual_yes_rate - predicted, 6)
            # sMAPE-знаменатель (среднее |факт| и |прогноз|), а не голый |факт|:
            # при факте=0.0 старый код подставлял denom=1.0 и тихо превращал
            # процентную ошибку в абсолютную, занижая итоговый MAPE. Симметричная
            # форма корректно определена и ограничена даже когда факт=0.
            denom = (abs(record.actual_yes_rate) + abs(predicted)) / 2.0 or 1.0
            record.abs_pct_error = round(abs(record.error) / denom, 6)
            # интервал вырожден (не калибровался/старая запись без полей) →
            # in_interval честно False, не «покрыто» — accuracy_summary такие
            # пары не считает вовсе (см. ниже), а не трактует как провал
            if fc.interval_high > fc.interval_low:
                record.in_interval = fc.interval_low <= record.actual_yes_rate <= fc.interval_high
        self._append_line(self._outcomes_path(geo), record.to_dict())

    def load_outcomes(self, geo: str) -> List[OutcomeRecord]:
        return [OutcomeRecord.from_dict(r)
                for r in self._read_ndjson(self._outcomes_path(geo))]

    # -- джойн прогноз↔факт (вход калибровки на исходах, Фаза 3) ----------
    def load_pairs(self, geo: str, product_ref: Optional[str] = None,
                   before: Optional[float] = None,
                   prior_version: Optional[str] = None
                   ) -> List[Tuple[ForecastRecord, OutcomeRecord]]:
        """Пары (прогноз, факт), сматченные по ``prediction_id``.

        Фильтры: продукт, отсечка по времени прогноза (``before``), версия
        приоров, породившая прогноз. Результат детерминированно отсортирован по
        (created_at, prediction_id) — вход обучения не зависит от порядка файла.
        """
        forecasts = {fc.prediction_id: fc for fc in self.load_forecasts(geo)}
        pairs: List[Tuple[ForecastRecord, OutcomeRecord]] = []
        for oc in self.load_outcomes(geo):
            fc = forecasts.get(oc.prediction_id)
            if fc is None:
                continue
            if product_ref is not None and fc.product_ref != product_ref:
                continue
            if before is not None and fc.created_at >= before:
                continue
            if prior_version is not None and fc.prior_version != prior_version:
                continue
            pairs.append((fc, oc))
        pairs.sort(key=lambda p: (p[0].created_at, p[0].prediction_id))
        return pairs

    # -- объекты Decision -------------------------------------------------
    def append_decision(self, decision: Decision) -> str:
        self._append_line(self._decisions_path(decision.geo), decision.to_dict())
        return decision.id

    def load_decisions(self, geo: str) -> List[Dict[str, Any]]:
        return self._read_ndjson(self._decisions_path(geo))

    def find_decision(self, geo: str,
                      decision_id: str) -> Optional[Dict[str, Any]]:
        for r in self._read_ndjson(self._decisions_path(geo)):
            if r.get("id") == decision_id:
                return r
        return None

    # -- статистика точности (простой срез для API/дашборда) --------------
    def accuracy_summary(self, geo: str,
                         product_ref: Optional[str] = None) -> Dict[str, Any]:
        """Сводка точности по закрытым парам: n, MAPE, покрытие интервала.

        ``coverage`` считается только по парам с НЕвырожденным калиброванным
        интервалом (``interval_high > interval_low`` — Фаза 2/``IKI_ACCURACY``
        реально посчитала ширину). Пары без калибровки (интервал = точка)
        честно исключаются, а не тянут coverage к 0% (старый баг) и не
        зачитываются как «покрыто» задним числом. ``coverage_n`` — сколько пар
        реально участвовало, чтобы 0 калиброванных пар не выглядели как 0%."""
        pairs = self.load_pairs(geo, product_ref=product_ref)
        n = len(pairs)
        if n == 0:
            return {"geo": geo.upper(), "product_ref": product_ref,
                    "n_pairs": 0, "mape": None, "coverage": None, "coverage_n": 0}
        mape = sum(oc.abs_pct_error for _, oc in pairs) / n
        calibrated = [(fc, oc) for fc, oc in pairs if fc.interval_high > fc.interval_low]
        coverage = (sum(1 for fc, oc in calibrated
                        if fc.interval_low <= oc.actual_yes_rate <= fc.interval_high)
                   / len(calibrated)) if calibrated else None
        return {"geo": geo.upper(), "product_ref": product_ref,
                "n_pairs": n, "mape": round(mape, 4),
                "coverage": round(coverage, 4) if coverage is not None else None,
                "coverage_n": len(calibrated)}


# Реэкспорт удобного помощника, чтобы вызовы шли через store.
__all__ = ["DecisionStore", "scenario_hash"]
