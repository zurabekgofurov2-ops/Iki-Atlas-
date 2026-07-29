"""World State Builder (модуль 13) — нормализованные записи → слепок среды.

Собирает из машинных записей единый ``WorldState``. При конфликте (один и тот
же числовой ключ из разных источников) выбирается САМЫЙ надёжный: меньший ранг
источника (1 — первичный/официальный) и выше уверенность — детерминированный
tie-break по ключу источника. Текстовые единицы попадают как факты с
ограничением по объёму. Результат финализируется в версию (контент-хэш).

Разрешение сущностей и граф знаний (модули 10, 12) — следующие слои; здесь
сущности пусты по умолчанию.
"""

from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional

from .model import Entity, Fact, NormalizedRecord, WorldState

_MAX_TEXT_FACTS = 40


class WorldStateBuilder:
    """Сборка версионированного World State из нормализованных записей."""

    def build(self, geo: str, records: List[NormalizedRecord],
              rank_by_source: Optional[Dict[str, int]] = None,
              clock: Callable[[], float] = time.time,
              parent_version: str = "") -> WorldState:
        rank_by_source = rank_by_source or {}

        # числовые факты: разрешение конфликтов по (ранг, -уверенность, ключ)
        best: Dict[str, NormalizedRecord] = {}
        text_records: List[NormalizedRecord] = []
        for r in records:
            if r.kind == "numeric":
                cur = best.get(r.key)
                if cur is None or self._prefer(r, cur, rank_by_source):
                    best[r.key] = r
            elif r.kind == "text":
                text_records.append(r)

        facts: List[Fact] = []
        for key in sorted(best):
            r = best[key]
            facts.append(Fact(key=key, value=r.value, unit=r.unit,
                              category=r.category, source_key=r.source_key,
                              published=r.published, confidence=r.confidence))
        # детерминированный порядок текстовых фактов
        text_records.sort(key=lambda r: (r.category, r.key))
        for r in text_records[:_MAX_TEXT_FACTS]:
            facts.append(Fact(key=r.key, value=r.value, category=r.category,
                              source_key=r.source_key, published=r.published,
                              confidence=r.confidence))

        ws = WorldState(geo=geo, facts=facts, entities=[], created_at=clock())
        return ws.finalize(parent_version=parent_version)

    @staticmethod
    def _prefer(cand: NormalizedRecord, cur: NormalizedRecord,
                rank_by_source: Dict[str, int]) -> bool:
        """Предпочесть кандидата текущему по (ранг, уверенность, ключ источника)."""
        rc = rank_by_source.get(cand.source_key, 9)
        rr = rank_by_source.get(cur.source_key, 9)
        if rc != rr:
            return rc < rr                     # меньший ранг = надёжнее
        if cand.confidence != cur.confidence:
            return cand.confidence > cur.confidence
        return cand.source_key < cur.source_key   # стабильный детерминизм
