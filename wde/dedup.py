"""Deduplication (модуль 9) — устранение дубликатов нормализованных записей.

Один и тот же факт, пришедший из нескольких источников/лент, схлопывается по
контент-хэшу (детерминированно, стабильный порядок — сохраняется первое
вхождение). Ничего не теряется молча: число отброшенных возвращается для
аудита. Разрешение сущностей (модуль 10) — отдельная ответственность.
"""

from __future__ import annotations

from typing import List, Tuple

from .model import NormalizedRecord


def dedupe(records: List[NormalizedRecord]) -> Tuple[List[NormalizedRecord], int]:
    """Вернуть (уникальные записи, число отброшенных дубликатов)."""
    seen = set()
    unique: List[NormalizedRecord] = []
    dropped = 0
    for r in records:
        rid = r.id or r.with_id().id
        if rid in seen:
            dropped += 1
            continue
        seen.add(rid)
        unique.append(r)
    return unique, dropped
