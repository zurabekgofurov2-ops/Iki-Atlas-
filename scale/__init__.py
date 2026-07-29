"""Слой масштабирования Iki — партиционированный приём/очистка/обработка, за флагом.

Делает ядро масштабируемым ПО АРХИТЕКТУРЕ: код никогда не грузит весь набор в память
(потоковые источники, партиционированное озеро, обработка партиция-за-партицией), а
значит предел объёма — это хранилище и вычисление (реальные серверы), не код.

Порты (:mod:`ports`) — контракты, в которые подключаются реальные бэкенды (S3/GCS,
Kafka/CDC, Spark/Ray, графовая БД). Локальная референс-реализация (:mod:`local`)
работает уже сейчас как один узел. Конвейер очистки грязных данных (:mod:`clean`),
канал приёма (:mod:`channel`), каталог+лайндж (:mod:`catalog`), партиционная
обработка (:mod:`process`). Детерминировано. Флаг ``IKI_SCALE`` (по умолчанию выкл).

ЧЕСТНАЯ ГРАНИЦА: реальный петабайт/эксабайт-объём требует РЕАЛЬНЫХ распределённых
бэкендов и серверов — здесь дана архитектура и локальный узел, а не развёрнутый кластер.
"""

from __future__ import annotations

from .ports import Source, ObjectStore, Partitioner, Executor
from .local import (StreamSource, LocalObjectStore, HashPartitioner,
                    TimePartitioner, SequentialExecutor)
from .clean import infer_schema, Cleaner, dedup_key
from .channel import IngestChannel
from .catalog import Catalog
from .process import PartitionedProcessor

__all__ = ["Source", "ObjectStore", "Partitioner", "Executor", "StreamSource",
           "LocalObjectStore", "HashPartitioner", "TimePartitioner",
           "SequentialExecutor", "infer_schema", "Cleaner", "dedup_key",
           "IngestChannel", "Catalog", "PartitionedProcessor"]
