"""Connector Manager (модуль 2) — реестр коннекторов + сбор с ретраями.

Оркеструет коннекторы: по виду источника выбирает коннектор, применяет ретрай с
ДЕТЕРМИНИРОВАННЫМ экспоненциальным backoff при временных сбоях (timeout/http),
эмитит структурные события и метрики. Реальные задержки инъектируются
(``sleep_fn``) — в тестах no-op, поэтому ретраи детерминированы и быстры.

Никаких скрытых зависимостей: сеть (``fetch_fn``), часы (``clock``) и сон
(``sleep_fn``) передаются снаружи.
"""

from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional

from ..model import FetchResult, SourceSpec
from ..observ import Observer
from .base import Connector, FetchFn, HttpConnector

#: статусы, при которых имеет смысл повтор (временные сбои)
_RETRIABLE = {"timeout", "http_error"}


class ConnectorManager:
    """Реестр коннекторов и сбор из набора источников."""

    def __init__(self, connectors: Optional[List[Connector]] = None,
                 max_retries: int = 2, base_backoff: float = 0.2,
                 sleep_fn: Callable[[float], None] = lambda s: None,
                 clock: Callable[[], float] = time.time):
        self._by_kind: Dict[str, Connector] = {}
        for c in (connectors or [HttpConnector()]):
            self._by_kind[c.kind] = c
        self._default = self._by_kind.get("http") or next(iter(self._by_kind.values()))
        self.max_retries = max_retries
        self.base_backoff = base_backoff
        self._sleep = sleep_fn
        self._clock = clock

    def register(self, connector: Connector) -> None:
        self._by_kind[connector.kind] = connector

    def _connector_for(self, source: SourceSpec) -> Connector:
        # api/rss/dataset/portal обслуживает http-коннектор, если нет спец.
        return self._by_kind.get(source.kind, self._default)

    def fetch_one(self, source: SourceSpec, fetch_fn: FetchFn, obs: Observer,
                  timeout: float = 6.0) -> FetchResult:
        """Забрать один источник с ретраями (детерминированный backoff)."""
        conn = self._connector_for(source)
        attempt = 0
        result = None
        while True:
            obs.emit("collect", "start", source=source.key, attempt=attempt)
            result = conn.fetch(source, fetch_fn, timeout, self._clock)
            if result.ok:
                obs.incr("collect.ok")
                obs.emit("collect", "ok", source=source.key, attempt=attempt)
                return result
            if result.status in _RETRIABLE and attempt < self.max_retries:
                delay = self.base_backoff * (2 ** attempt)   # экспоненциальный
                obs.incr("collect.retry")
                obs.emit("collect", "error", source=source.key, attempt=attempt,
                         status=result.status, retry_in=round(delay, 3))
                self._sleep(delay)
                attempt += 1
                continue
            obs.incr("collect.fail")
            obs.emit("collect", "error", source=source.key, attempt=attempt,
                     status=result.status, final=True)
            return result

    def collect(self, sources: List[SourceSpec], fetch_fn: FetchFn,
                obs: Observer, timeout: float = 6.0) -> List[FetchResult]:
        """Собрать все источники по порядку (детерминированно). Сбои сохраняются
        как FetchResult (для аудита), сбор не прерывается."""
        results: List[FetchResult] = []
        t0 = self._clock()
        for src in sources:
            results.append(self.fetch_one(src, fetch_fn, obs, timeout))
        obs.timing("collect.total", self._clock() - t0)
        obs.incr("collect.sources", len(sources))
        return results
