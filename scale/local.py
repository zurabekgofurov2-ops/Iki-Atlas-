"""Локальная референс-реализация портов — работает уже сейчас, как один узел.

Партиционированное NDJSON-озеро на диске (потоковая запись/чтение — память O(строка),
не O(датасета)), стабильный хэш-партиционер (детерминизм между прогонами) и
последовательный исполнитель. Реальные бэкенды (S3/Kafka/Spark) реализуют те же
порты — код ядра их не различает.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional

from .. import config
from .ports import Source, ObjectStore, Partitioner, Executor


def _stable_shard(key: Any, n: int) -> int:
    return int(hashlib.md5(str(key).encode("utf-8")).hexdigest(), 16) % max(1, n)


class StreamSource(Source):
    """Источник-поток: фабрика итераторов (перечитываемый). Одна логическая партиция."""

    def __init__(self, iter_factory: Callable[[], Iterator[Dict[str, Any]]],
                 name: str = "stream"):
        self._factory = iter_factory
        self._name = name

    def partitions(self) -> List[str]:
        return [self._name]

    def read(self, partition: str) -> Iterator[Dict[str, Any]]:
        return iter(self._factory())


class LocalObjectStore(ObjectStore):
    """Диск-озеро: {root}/{dataset}/{partition}.ndjson, потоковые запись и чтение."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.scale_dir()

    def _pfile(self, dataset: str, partition: str) -> Path:
        return self.root / dataset / f"{partition}.ndjson"

    def write(self, dataset: str, partition: str,
              records: Iterable[Dict[str, Any]]) -> int:
        p = self._pfile(dataset, partition)
        p.parent.mkdir(parents=True, exist_ok=True)
        n = 0
        with p.open("a", encoding="utf-8") as f:              # append, потоково
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
                n += 1
        return n

    def read(self, dataset: str, partition: str) -> Iterator[Dict[str, Any]]:
        p = self._pfile(dataset, partition)
        if not p.exists():
            return
        with p.open("r", encoding="utf-8") as f:              # по строке — O(строка) память
            for line in f:
                line = line.strip()
                if line:
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        continue

    def partitions(self, dataset: str) -> List[str]:
        d = self.root / dataset
        if not d.exists():
            return []
        return sorted(f.stem for f in d.glob("*.ndjson"))

    def replace(self, dataset: str, partition: str,
                records: Iterable[Dict[str, Any]]) -> int:
        """Перезаписать партицию (усечь → записать) — атомарно через tmp+replace."""
        import os
        p = self._pfile(dataset, partition)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".ndjson.tmp")
        n = 0
        with tmp.open("w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
                n += 1
        os.replace(tmp, p)
        return n


class HashPartitioner(Partitioner):
    """Стабильный хэш по ключу → шард (детерминированно между прогонами)."""

    def __init__(self, key_field: str, n_shards: int = 16):
        self.key_field = key_field
        self.n_shards = n_shards

    def partition_of(self, record: Dict[str, Any]) -> str:
        key = record.get(self.key_field, "")
        return f"shard{_stable_shard(key, self.n_shards):04d}"


class TimePartitioner(Partitioner):
    """Партиционирование по времени (день/окно) — для стримов/временных рядов."""

    def __init__(self, time_field: str, bucket: int = 1):
        self.time_field = time_field
        self.bucket = max(1, int(bucket))        # ноль → ZeroDivisionError (#20)

    def partition_of(self, record: Dict[str, Any]) -> str:
        try:
            t = int(float(record.get(self.time_field, 0)))
        except (TypeError, ValueError):
            t = 0
        return f"t{t // self.bucket:08d}"


class SequentialExecutor(Executor):
    """Локальный исполнитель (детерминированный). Заменяется на Spark/Ray-адаптер."""

    def map(self, fn: Callable[[Any], Any], items: List[Any]) -> List[Any]:
        return [fn(x) for x in items]


__all__ = ["StreamSource", "LocalObjectStore", "HashPartitioner", "TimePartitioner",
           "SequentialExecutor"]
