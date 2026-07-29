"""Каталог датасетов и лайндж — происхождение данных (как в Foundry).

Хранит схемы, партиции, счётчики и рёбра происхождения (какой трансформ из каких
входов породил выход). Персистит компактный JSON. Детерминированно.

ОГОВОРКА (code-review #19): это ОДНОПИСАТЕЛЬНАЯ референс-реализация. load→mutate→save
не атомарен, поэтому при ПАРАЛЛЕЛЬНЫХ писателях возможны потерянные обновления, а
``count`` может расходиться с реальностью после компакции (``record`` только
прибавляет). Для истинного значения — пересчёт из партиций (``PartitionedProcessor.
count``). В проде на реальном бэкенде каталог заменяется транзакционным метастором
(внешняя координация), реализующим тот же интерфейс.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import config


class Catalog:
    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.scale_dir()

    def _path(self) -> Path:
        return self.root / "_catalog.json"

    def _load(self) -> Dict[str, Any]:
        p = self._path()
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        return {"datasets": {}, "lineage": []}

    def _save(self, cat: Dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self._path().write_text(json.dumps(cat, ensure_ascii=False, indent=1),
                                encoding="utf-8")

    def register(self, dataset: str, schema: Dict[str, str]) -> None:
        cat = self._load()
        cat["datasets"].setdefault(dataset, {"schema": {}, "partitions": {}, "count": 0})
        cat["datasets"][dataset]["schema"] = schema
        self._save(cat)

    def record(self, dataset: str, partition: str, count: int) -> None:
        cat = self._load()
        ds = cat["datasets"].setdefault(dataset, {"schema": {}, "partitions": {}, "count": 0})
        ds["partitions"][partition] = ds["partitions"].get(partition, 0) + count
        ds["count"] = sum(ds["partitions"].values())
        self._save(cat)

    def add_lineage(self, op: str, inputs: List[str], output: str,
                    meta: Optional[Dict[str, Any]] = None) -> None:
        cat = self._load()
        cat["lineage"].append({"op": op, "inputs": list(inputs), "output": output,
                               "meta": meta or {}})
        self._save(cat)

    def lineage_of(self, dataset: str) -> List[Dict[str, Any]]:
        return [e for e in self._load()["lineage"] if e["output"] == dataset]

    def summary(self) -> Dict[str, Any]:
        cat = self._load()
        return {"datasets": {d: {"count": v["count"],
                                 "partitions": len(v["partitions"])}
                             for d, v in cat["datasets"].items()},
                "lineage_edges": len(cat["lineage"])}


__all__ = ["Catalog"]
