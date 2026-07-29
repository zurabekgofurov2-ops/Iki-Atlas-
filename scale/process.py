"""Партиционная обработка — map/reduce по партициям с ограниченной памятью.

Обрабатывает датасет ПАРТИЦИЯ-ЗА-ПАРТИЦИЕЙ (или параллельно по узлам через
``Executor``): каждая партиция читается потоком, поэтому рабочая память — размер
одной партиции, а не всего датасета. Так объём ограничен только числом узлов и
хранилищем, не кодом. Компакция-дедуп идёт по шарду (одинаковые записи в одном
шарде — полный дедуп при ограниченной памяти на шард).
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterator, List, Optional

from .ports import ObjectStore, Executor
from .local import SequentialExecutor
from .clean import dedup_key


class PartitionedProcessor:
    def __init__(self, store: ObjectStore, executor: Optional[Executor] = None):
        self.store = store
        self.executor = executor or SequentialExecutor()

    def map_partitions(self, dataset: str,
                       map_fn: Callable[[Iterator[Dict[str, Any]]], Any]) -> List[Any]:
        """Применить map_fn к потоку записей каждой партиции; вернуть частичные."""
        parts = self.store.partitions(dataset)
        return self.executor.map(
            lambda p: map_fn(self.store.read(dataset, p)), parts)

    def aggregate(self, dataset: str,
                  map_fn: Callable[[Iterator[Dict[str, Any]]], Any],
                  reduce_fn: Callable[[Any, Any], Any], initial: Any) -> Any:
        """Map по партициям → reduce частичных (map-reduce, память O(партиция))."""
        acc = initial
        for partial in self.map_partitions(dataset, map_fn):
            acc = reduce_fn(acc, partial)
        return acc

    def count(self, dataset: str) -> int:
        return self.aggregate(dataset, lambda it: sum(1 for _ in it),
                              lambda a, b: a + b, 0)

    def count_by(self, dataset: str, field: str) -> Dict[str, int]:
        from collections import Counter

        def m(it):
            c = Counter()
            for r in it:
                c[str(r.get(field, ""))] += 1
            return c

        def red(a, b):
            a.update(b); return a
        return dict(self.aggregate(dataset, m, red, Counter()))

    def compact_dedup(self, dataset: str) -> Dict[str, Any]:
        """Полный дедуп по шардам (одинаковые записи в одном шарде): перезапись."""
        removed = 0
        kept = 0
        for p in self.store.partitions(dataset):
            seen = set()
            uniq = []
            for r in self.store.read(dataset, p):        # память O(шард), не датасета
                if not isinstance(r, dict):
                    removed += 1
                    continue
                k = dedup_key(r)
                if k in seen:
                    removed += 1
                    continue
                seen.add(k); uniq.append(r)
            # ПЕРЕЗАПИСЬ партиции уникальными через контрактный replace (работает на
            # любом бэкенде; append-only write здесь дублировал бы данные) — code-review #7
            self.store.replace(dataset, p, uniq)
            kept += len(uniq)
        return {"dataset": dataset, "kept": kept, "removed_dupes": removed}


__all__ = ["PartitionedProcessor"]
