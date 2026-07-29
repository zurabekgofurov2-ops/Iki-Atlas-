"""Веса надёжности сценариев по источникам (Слой A, механизм 4).

Прогноз перестаёт одинаково доверять регулятору и блогу. Вес сценария —
произведение трёх множителей, уже вычисленных цепочкой приёма:

    вес = ранг_источника × достоверность × свежесть

* **ранг** — официальный/первичный источник (``SourcedFact.official``) весит
  больше вторичного;
* **достоверность** — прошёл ли факт проверку Алгоритма 5
  (``SourcedFact.verified``);
* **свежесть** — экспоненциальное затухание с возрастом публикации
  относительно допуска категории (``a5_verify.FRESHNESS_DAYS``).

``based_on`` сценария (``ScenarioDraft.based_on``) резолвится обратным джойном на
факты базы А4. Нерезолвимый ключ → равный вес и пометка ``low_provenance``:
методология честно сообщает, что опора слабая, а не притворяется уверенной.
Детерминированно; при ``today=None`` свежесть = 1 (для воспроизводимых тестов).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from ..intake.a5_verify import FRESHNESS_DAYS

_RANK_OFFICIAL = 1.0
_RANK_SECONDARY = 0.5
_VERIFIED_YES = 1.0
_VERIFIED_UNKNOWN = 0.6
_VERIFIED_NO = 0.3


@dataclass
class ReliabilityResult:
    """Нормированные веса одобренных сценариев + провенанс."""

    weights: List[float]                 # выровнены с approved-драфтами, Σ = 1
    per_source: Dict[str, float] = field(default_factory=dict)  # ключ факта → вес
    low_provenance: bool = False
    unresolved_share: float = 0.0
    top_sources: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "weights": [round(w, 4) for w in self.weights],
            "low_provenance": self.low_provenance,
            "unresolved_share": round(self.unresolved_share, 3),
            "top_sources": list(self.top_sources),
        }


def _parse_date(s: str) -> Optional[date]:
    try:
        return datetime.strptime((s or "")[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _freshness(published: str, category: str, today: Optional[date]) -> float:
    if today is None:
        return 1.0
    d = _parse_date(published)
    if d is None:
        return 0.5                        # недатированное — половинная свежесть
    age = max((today - d).days, 0)
    limit = FRESHNESS_DAYS.get(category, 365)
    return math.exp(-age / max(limit, 1))


def _fact_weight(fact, today: Optional[date]) -> float:
    rank = _RANK_OFFICIAL if getattr(fact, "official", False) else _RANK_SECONDARY
    v = getattr(fact, "verified", None)
    ver = _VERIFIED_YES if v is True else (_VERIFIED_NO if v is False
                                           else _VERIFIED_UNKNOWN)
    fresh = _freshness(getattr(fact, "published", ""), getattr(fact, "category", ""),
                       today)
    return rank * ver * fresh


def weights(approved_drafts: List[Any], facts: List[Any],
            today: Optional[date] = None,
            low_provenance_threshold: float = 0.5) -> ReliabilityResult:
    """Веса одобренных сценариев по надёжности их источников (Σ = 1)."""
    n = len(approved_drafts)
    if n == 0:
        return ReliabilityResult(weights=[])

    by_key: Dict[str, Any] = {}
    for f in facts or []:
        k = getattr(f, "key", None)
        if k:
            by_key.setdefault(k, f)

    raw: List[float] = []
    per_source: Dict[str, float] = {}
    unresolved = 0
    for d in approved_drafts:
        refs = list(getattr(d, "based_on", []) or [])
        fw = []
        for r in refs:
            f = by_key.get(r)
            if f is not None:
                w = _fact_weight(f, today)
                fw.append(w)
                per_source[r] = per_source.get(r, 0.0) + w
        if fw:
            raw.append(sum(fw) / len(fw))
        else:
            raw.append(_RANK_SECONDARY)   # нет опоры → базовый (низкий) вес
            unresolved += 1

    total = sum(raw)
    norm = [w / total for w in raw] if total > 0 else [1.0 / n] * n
    unresolved_share = unresolved / n
    top = [k for k, _ in sorted(per_source.items(), key=lambda kv: -kv[1])[:5]]
    return ReliabilityResult(
        weights=norm, per_source=per_source,
        low_provenance=unresolved_share > low_provenance_threshold,
        unresolved_share=unresolved_share, top_sources=top)
