"""Connector SDK (модуль 3) — интерфейс коннектора + generic HTTP-реализация.

Коннектор изолирует ТРАНСПОРТ от бизнес-логики: он получает описание источника
(``SourceSpec``) и ИНЪЕКТИРУЕМУЮ функцию сети (``fetch_fn``), и возвращает
детерминированный ``FetchResult`` — успех либо ЗАФИКСИРОВАННУЮ ошибку (никогда
не бросает исключение на ожидаемом сбое; данные не теряются молча). Благодаря
инъекции сети весь конвейер тестируется офлайн и детерминирован.

Новый источник добавляется реализацией ``Connector`` без переработки ядра
(инвариант: enterprise-коннекторы без core redesign).
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Callable, Optional

from ..model import FetchResult, SourceSpec

#: тип инъектируемой функции сети: (url, timeout) -> текст ответа
FetchFn = Callable[[str, Optional[float]], str]

_CONTENT_TYPE_BY_KIND = {"api": "json", "rss": "xml", "dataset": "text",
                         "portal": "html"}


class Connector(ABC):
    """Контракт коннектора источника (Connector SDK)."""

    kind: str = "generic"

    @abstractmethod
    def fetch(self, source: SourceSpec, fetch_fn: FetchFn,
              timeout: float = 6.0,
              clock: Callable[[], float] = time.time) -> FetchResult:
        """Забрать данные источника. Возвращает FetchResult, не бросает."""
        raise NotImplementedError


class HttpConnector(Connector):
    """Универсальный HTTP-коннектор для api/rss/dataset/portal (GET-доступ).

    Легальность проверяется до сети: источник с ``terms_allow_automated=False``
    не запрашивается (возвращается статус ``banned``).
    """

    kind = "http"

    def fetch(self, source: SourceSpec, fetch_fn: FetchFn,
              timeout: float = 6.0,
              clock: Callable[[], float] = time.time) -> FetchResult:
        now = clock()
        if not source.terms_allow_automated:
            return FetchResult(source_key=source.key, url=source.url, ok=False,
                               fetched_at=now, status="banned",
                               error="ToS источника не допускает автоматический доступ")
        try:
            content = fetch_fn(source.url, timeout)
        except TimeoutError as e:
            return FetchResult(source.key, source.url, False, now,
                               status="timeout", error=str(e))
        except Exception as e:                 # сетевой/транспортный сбой
            return FetchResult(source.key, source.url, False, now,
                               status="http_error", error=str(e))
        if not content or not content.strip():
            return FetchResult(source.key, source.url, False, now,
                               status="empty", error="пустой ответ")
        ctype = _CONTENT_TYPE_BY_KIND.get(source.kind, "text")
        return FetchResult(source_key=source.key, url=source.url, ok=True,
                           fetched_at=now, content=content, content_type=ctype,
                           status="ok")
