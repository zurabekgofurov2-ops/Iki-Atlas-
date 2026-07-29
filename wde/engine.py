"""World Data Engine — оркестратор всей подсистемы внешних данных.

Единственная точка, тянущая конвейер целиком и детерминированно:

  источники → (кэш) → коннекторы → иммутабельное сырьё → нормализация →
  дедуп → сборка World State → версионирование.

Все зависимости инъектируются (сеть ``fetch_fn``, часы ``clock``, хранилища,
кэш, наблюдатель) — никаких скрытых связей, полная тестируемость офлайн.
Результат — версионированный ``WorldState``, который единственный видит
симуляция (инвариант 2).
"""

from __future__ import annotations

import time
from typing import Callable, List, Optional

from .cache import CacheEngine
from .connectors.manager import ConnectorManager
from .dedup import dedupe
from .model import SourceSpec, WorldState
from .normalize import Normalizer
from .observ import Observer
from .storage import RawStore, WorldStateStore
from .world_state import WorldStateBuilder


class WorldDataEngine:
    """Оркестратор WDE. По умолчанию собирает компоненты из конфигурации."""

    def __init__(self, raw_store: Optional[RawStore] = None,
                 ws_store: Optional[WorldStateStore] = None,
                 cache: Optional[CacheEngine] = None,
                 manager: Optional[ConnectorManager] = None,
                 normalizer: Optional[Normalizer] = None,
                 builder: Optional[WorldStateBuilder] = None,
                 clock: Callable[[], float] = time.time):
        self._clock = clock
        self.raw_store = raw_store if raw_store is not None else RawStore()
        self.ws_store = ws_store if ws_store is not None else WorldStateStore()
        self.cache = cache if cache is not None else CacheEngine(clock=clock)
        self.manager = manager or ConnectorManager(clock=clock)
        self.normalizer = normalizer or Normalizer()
        self.builder = builder or WorldStateBuilder()

    def build_world_state(self, geo: str, sources: List[SourceSpec],
                          fetch_fn: Callable[[str, Optional[float]], str],
                          timeout: float = 6.0,
                          observer: Optional[Observer] = None) -> WorldState:
        """Собрать и опубликовать очередную версию World State (детерминированно)."""
        obs = observer or Observer(clock=self._clock)
        category_by_source = {s.key: s.category for s in sources}
        rank_by_source = {s.key: s.rank for s in sources}

        # -- сбор с кэшем -------------------------------------------------
        results = []
        for s in sources:
            cached = self.cache.get(s.key, s.url)
            if cached is not None:
                obs.incr("cache.hit")
                results.append(cached)
                continue
            res = self.manager.fetch_one(s, fetch_fn, obs, timeout)
            self.cache.put(res)
            results.append(res)

        # -- иммутабельное сырьё -----------------------------------------
        raws = self.normalizer.to_raw(results, category_by_source)
        added = self.raw_store.put(geo, raws)
        obs.incr("raw.stored", added)

        # -- нормализация → дедуп ----------------------------------------
        norm = self.normalizer.normalize(raws)
        unique, dropped = dedupe(norm)
        obs.incr("dedup.dropped", dropped)
        obs.incr("facts.candidates", len(unique))

        # -- сборка и версионирование World State ------------------------
        parent = self.ws_store.active_version(geo)
        ws = self.builder.build(geo, unique, rank_by_source, self._clock, parent)
        ws.meta["observability"] = obs.snapshot()
        ws.meta["cache"] = self.cache.stats()
        self.ws_store.publish(ws)
        obs.emit("world_state", "ok", version=ws.version, facts=ws.record_count)
        return ws

    def load_world_state(self, geo: str) -> Optional[WorldState]:
        """Активный World State (то, что потребляет симуляция)."""
        return self.ws_store.load_active(geo)
