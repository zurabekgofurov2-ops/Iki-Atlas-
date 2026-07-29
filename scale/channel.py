"""Канал приёма — «наполняет» серверы потоково и партиционированно.

Читает источник ПОТОКОМ, очищает грязь, отбрасывает по качеству, партиционирует по
шардам и пишет в озеро БАТЧАМИ. Пиковая память — O(batch), а не O(датасета): объём
не ограничен кодом. Дедуп внутри батча + метка контент-id (полный дедуп — компакция
по шардам, см. :mod:`process`). Пишет лайндж в каталог. Детерминированно.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, Optional

from .ports import Source, ObjectStore, Partitioner
from .clean import Cleaner, infer_schema, dedup_key
from .catalog import Catalog


class IngestChannel:
    """Governed-совместимый канал: источник → очистка → партиции → озеро."""

    def __init__(self, store: ObjectStore, partitioner: Partitioner,
                 cleaner: Optional[Cleaner] = None,
                 catalog: Optional[Catalog] = None):
        self.store = store
        self.partitioner = partitioner
        self.cleaner = cleaner
        self.catalog = catalog

    def ingest(self, source: Source, dataset: str, batch_size: int = 1000,
               min_quality: float = 0.0, sample_for_schema: int = 200
               ) -> Dict[str, Any]:
        """Принять источник в датасет озера. Память ограничена ``batch_size``."""
        cleaner = self.cleaner
        report = {"dataset": dataset, "read": 0, "written": 0,
                  "dropped_quality": 0, "dropped_dupes": 0, "issues": 0,
                  "partitions": set(), "peak_batch": 0}

        for part in source.partitions():
            it = source.read(part)
            # авто-схема из первых записей, если очиститель не задан
            if cleaner is None:
                sample = []
                buffered = []
                for r in it:
                    sample.append(r); buffered.append(r)
                    if len(sample) >= sample_for_schema:
                        break
                schema = infer_schema(sample)
                cleaner = Cleaner(schema)
                if self.catalog:
                    self.catalog.register(dataset, schema)
                it = _chain(buffered, it)

            batch = []
            batch_dedup = set()
            for raw in it:
                report["read"] += 1
                clean, quality, issues = cleaner.clean(raw)
                if issues:
                    report["issues"] += 1
                if quality < min_quality:
                    report["dropped_quality"] += 1
                    continue
                dk = dedup_key(clean)
                if dk in batch_dedup:
                    report["dropped_dupes"] += 1
                    continue
                batch_dedup.add(dk)
                batch.append(clean)
                if len(batch) >= batch_size:
                    report["peak_batch"] = max(report["peak_batch"], len(batch))
                    self._flush(dataset, batch, report)
                    batch, batch_dedup = [], set()
            if batch:
                report["peak_batch"] = max(report["peak_batch"], len(batch))
                self._flush(dataset, batch, report)

        report["partitions"] = sorted(report["partitions"])
        if self.catalog:
            self.catalog.add_lineage("ingest", inputs=["<source>"], output=dataset,
                                     meta={"written": report["written"]})
        return report

    def _flush(self, dataset: str, batch, report) -> None:
        by_shard = defaultdict(list)
        for rec in batch:
            by_shard[self.partitioner.partition_of(rec)].append(rec)
        for shard, recs in by_shard.items():
            n = self.store.write(dataset, shard, recs)
            report["written"] += n
            report["partitions"].add(shard)
            if self.catalog:
                self.catalog.record(dataset, shard, n)


def _chain(head, tail):
    for x in head:
        yield x
    for x in tail:
        yield x


__all__ = ["IngestChannel"]
