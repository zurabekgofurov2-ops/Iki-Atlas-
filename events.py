"""Лента мировых событий (контур 24/7) -- Event Store + матчер к причинному графу.

Append-only NDJSON, тот же стиль, что ``decision/store.py``/``api/audit.py``.
Событие рождается из находки новостного коннектора (``iki.worldnews``),
опционально привязывается к корню причинного графа (``iki.causal.graph``,
см. :func:`match_root`), и опционально несёт тактическую рекомендацию,
рассчитанную фоновым демоном (см. ``iki.events_daemon``).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config
from .worldnews import NewsItem

#: категория новостного источника -> ключ корня причинного графа, если
#: заголовок/выдержка содержит одно из ключевых слов. Эвристика, не ML --
#: та же идея, что доменный whitelist iki/intake/sources.py: простое явное
#: правило лучше непрозрачной модели там, где хватает точности.
#:
#: Границы слова ОБЯЗАТЕЛЬНЫ (\\b, не голый substring): "ставк" наивной
#: substring-проверкой ложно ловит "выСТАВКа" -- тот же класс шаблонного шума,
#: от которого предостерегает docstring discovery_engine.py в каноне (широкое
#: совпадение по подстроке маскируется под сигнал, будучи частью другого слова).
_ROOT_KEYWORDS: Dict[str, List[str]] = {
    "central_bank.policy_rate": ["ключев\\w*", "ставк\\w*", "policy rate", "учётн\\w*"],
    "central_bank.inflation_rate": ["инфляц\\w*", "inflation"],
    "market.competitor_rate_rel": ["конкурент\\w*", "снизил ставку", "тариф\\w*"],
    "media.sentiment": ["настроени\\w*", "sentiment"],
}
_ROOT_PATTERNS: Dict[str, "re.Pattern"] = {
    root_key: re.compile(r"\b(?:" + "|".join(words) + r")\b", re.IGNORECASE | re.UNICODE)
    for root_key, words in _ROOT_KEYWORDS.items()
}


def match_root(headline: str, summary: str = "") -> Optional[str]:
    """Текст новости -> ключ корня причинного графа, эвристикой по ключевым
    словам (см. _ROOT_KEYWORDS, с границами слова). None, если совпадений
    нет -- честно, а не подгонка под первый попавшийся корень."""
    text = f"{headline} {summary}"
    for root_key, pattern in _ROOT_PATTERNS.items():
        if pattern.search(text):
            return root_key
    return None


@dataclass
class WorldEvent:
    event_id: str
    ts: float
    headline: str
    summary: str = ""
    source_key: str = ""
    link: str = ""
    root_key: Optional[str] = None
    recommendation: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"event_id": self.event_id, "ts": self.ts, "headline": self.headline,
                "summary": self.summary, "source_key": self.source_key,
                "link": self.link, "root_key": self.root_key,
                "recommendation": self.recommendation}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "WorldEvent":
        return cls(event_id=d["event_id"], ts=d["ts"], headline=d["headline"],
                   summary=d.get("summary", ""), source_key=d.get("source_key", ""),
                   link=d.get("link", ""), root_key=d.get("root_key"),
                   recommendation=d.get("recommendation"))

    @staticmethod
    def from_news_item(item: NewsItem) -> "WorldEvent":
        eid = hashlib.sha1(item.dedup_key().encode("utf-8")).hexdigest()[:16]
        return WorldEvent(event_id=eid, ts=item.fetched_at, headline=item.title,
                          summary=item.summary, source_key=item.source_key,
                          link=item.link, root_key=match_root(item.title, item.summary))


class EventStore:
    """Append-only журнал мировых событий + очередь пересчёта по корню графа."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.events_dir()
        self._path = self.root / "events.ndjson"
        self._by_id: Dict[str, WorldEvent] = {}
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        with self._path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ev = WorldEvent.from_dict(d)
                self._by_id[ev.event_id] = ev   # последняя запись по id побеждает

    def _append(self, ev: WorldEvent) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")

    def add_if_new(self, ev: WorldEvent) -> bool:
        """Идемпотентно по event_id (= хэш источник+ссылка) -- одна и та же
        новость с нескольких лент или повторный сбор не дублируется."""
        if ev.event_id in self._by_id:
            return False
        self._append(ev)
        self._by_id[ev.event_id] = ev
        return True

    def attach_recommendation(self, event_id: str, recommendation: Dict[str, Any]) -> None:
        """Дописать рекомендацию к уже существующему событию -- новая версия
        строки (леджер append-only, чтения берут последнюю по event_id)."""
        ev = self._by_id.get(event_id)
        if ev is None:
            raise KeyError(event_id)
        ev.recommendation = recommendation
        self._append(ev)

    def recent(self, since: Optional[float] = None, limit: int = 200) -> List[WorldEvent]:
        """Новые первыми; ``since`` -- только события строго позже метки (для
        короткого поллинга ``GET /api/events?since=``)."""
        items = sorted(self._by_id.values(), key=lambda e: e.ts, reverse=True)
        if since is not None:
            items = [e for e in items if e.ts > since]
        return items[:limit]


__all__ = ["WorldEvent", "EventStore", "match_root"]
