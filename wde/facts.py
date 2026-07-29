"""Fact Extraction (модуль 11) — извлечение + ВАЛИДАЦИЯ фактов из сырья.

Надстройка над :mod:`normalize`: извлечённые числовые факты проверяются на
физическую правдоподобность (границы по типу показателя). Неправдоподобные
значения не теряются молча — они отбраковываются с причиной (аудит). Так в
World State не попадает мусор (например, «ставка 5000%» из битого парсинга).
Детерминированно.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

from .model import NormalizedRecord, RawRecord
from .normalize import Normalizer

#: границы правдоподобия числовых фактов (доля/относительная величина)
PLAUSIBLE_BOUNDS: Dict[str, Tuple[float, float]] = {
    "central_bank.policy_rate": (0.0, 2.0),        # 0–200% ставка
    "central_bank.inflation_rate": (-0.5, 5.0),    # дефляция..гиперинфляция
    "central_bank.fx_rate_usd": (1e-4, 1e6),
}


class FactExtractor:
    """Извлечение фактов с валидацией правдоподобия (отбраковка с причиной)."""

    def __init__(self, normalizer: Normalizer = None):
        self._norm = normalizer or Normalizer()

    def extract(self, raw_records: List[RawRecord]
                ) -> Tuple[List[NormalizedRecord], List[Dict[str, str]]]:
        """Вернуть (правдоподобные факты+тексты, отбракованные с причиной)."""
        records = self._norm.normalize(raw_records)
        kept: List[NormalizedRecord] = []
        rejected: List[Dict[str, str]] = []
        for r in records:
            if r.kind == "numeric":
                lo, hi = PLAUSIBLE_BOUNDS.get(r.key, (float("-inf"), float("inf")))
                try:
                    v = float(r.value)
                except (TypeError, ValueError):
                    rejected.append({"key": r.key, "reason": "не число",
                                     "source": r.source_key})
                    continue
                if not (lo <= v <= hi):
                    rejected.append({"key": r.key, "value": str(v),
                                     "reason": f"вне диапазона [{lo}; {hi}]",
                                     "source": r.source_key})
                    continue
            kept.append(r)
        return kept, rejected
