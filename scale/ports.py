"""Порты слоя масштабирования — абстракции, в которые подключаются реальные бэкенды.

Ключ к «безлимитному» объёму: код НИКОГДА не грузит весь набор в память. Источник
отдаёт записи ПОТОКОМ по партициям; хранилище пишет/читает по партициям; обработка
идёт партиция-за-партицией (или параллельно по узлам). Тогда предел объёма — это
хранилище и вычисление (реальные серверы), а не код.

Реальные адаптеры (S3/GCS-объектное хранилище, Kafka/CDC-стрим, Spark/Ray-исполнитель,
графовая БД) реализуют эти же интерфейсы — ядро Iki их не замечает. Здесь — контракты
и (в ``local.py``) встроенная референс-реализация, работающая уже сейчас.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Iterable, Iterator, List


class Source(ABC):
    """Источник сырья: перечисляет партиции и ПОТОКОВО отдаёт записи каждой."""

    @abstractmethod
    def partitions(self) -> List[str]:
        """Ключи партиций источника (шардов/файлов/тем/окон)."""

    @abstractmethod
    def read(self, partition: str) -> Iterator[Dict[str, Any]]:
        """Итератор сырых записей партиции (НЕ материализует всё сразу)."""


class ObjectStore(ABC):
    """Партиционированное объектное хранилище (озеро данных)."""

    @abstractmethod
    def write(self, dataset: str, partition: str,
              records: Iterable[Dict[str, Any]]) -> int:
        """Дописать записи в партицию датасета. Вернуть число записанных."""

    @abstractmethod
    def read(self, dataset: str, partition: str) -> Iterator[Dict[str, Any]]:
        """Потоковый итератор записей партиции."""

    @abstractmethod
    def partitions(self, dataset: str) -> List[str]:
        """Список партиций датасета."""

    @abstractmethod
    def replace(self, dataset: str, partition: str,
                records: Iterable[Dict[str, Any]]) -> int:
        """ПЕРЕЗАПИСАТЬ партицию (усечь и записать заново) — для компакции/дедупа.

        Без этой операции компакция на append-only бэкенде дублировала бы данные."""


class Partitioner(ABC):
    """Назначение записи в партицию/шард (для горизонтального масштаба)."""

    @abstractmethod
    def partition_of(self, record: Dict[str, Any]) -> str:
        ...


class Executor(ABC):
    """Исполнитель map по элементам: локальный, пул процессов или Spark/Ray."""

    @abstractmethod
    def map(self, fn: Callable[[Any], Any], items: List[Any]) -> List[Any]:
        ...


__all__ = ["Source", "ObjectStore", "Partitioner", "Executor"]
