"""Cache Engine (модуль 7) — детерминированный кэш ответов источников с TTL.

Снижает стоимость и нагрузку на источники: повторный запрос в пределах TTL
берётся из кэша, а не из сети. Часы инъектируются (``clock``) → поведение
детерминировано и тестируемо. Ключ кэша — (источник, url); хранится последний
``FetchResult`` и время. Только успешные ответы кэшируются (сбои не кэшируем,
чтобы дать шанс повтору).
"""

from __future__ import annotations

import time
from typing import Callable, Dict, Optional, Tuple

from .model import FetchResult


class CacheEngine:
    """In-memory кэш ответов с TTL (детерминированный при заданных часах)."""

    def __init__(self, ttl_seconds: float = 3600.0,
                 clock: Callable[[], float] = time.time):
        self.ttl = ttl_seconds
        self._clock = clock
        self._store: Dict[Tuple[str, str], FetchResult] = {}
        self.hits = 0
        self.misses = 0

    def _key(self, source_key: str, url: str) -> Tuple[str, str]:
        return (source_key, url)

    def get(self, source_key: str, url: str) -> Optional[FetchResult]:
        item = self._store.get(self._key(source_key, url))
        if item is None:
            self.misses += 1
            return None
        if (self._clock() - item.fetched_at) > self.ttl:
            self.misses += 1
            return None                        # протух
        self.hits += 1
        return item

    def put(self, result: FetchResult) -> None:
        if result.ok:                          # кэшируем только успех
            self._store[self._key(result.source_key, result.url)] = result

    def stats(self) -> Dict[str, float]:
        total = self.hits + self.misses
        return {"hits": self.hits, "misses": self.misses,
                "hit_rate": round(self.hits / total, 4) if total else 0.0,
                "size": len(self._store)}
