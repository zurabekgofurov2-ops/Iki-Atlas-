# -*- coding: utf-8 -*-
"""Конкурентная разведка на публичных данных — узкий, честный слой (Фаза D).

За флагом ``IKI_COMPETITOR_INTEL`` (см. :func:`iki.config.competitor_intel_default`).

**Что это НЕ.** Это НЕ порт ``iki.osint`` из канонического iki-platform (DNS-over-
HTTPS/RDAP/crt.sh/breach-RSS) — тот модуль про security-recon (домены, IP,
утечки), physически отсутствует в этом форке и к бизнес-задаче не относится.
Тем не менее АРХИТЕКТУРНЫЙ ПАТТЕРН governed-каскада ``iki.osint`` — мандат
(явно занесённый конкурент, не открытый скан кого угодно), аудит, «наводки, не
вердикты» — сохранён здесь, просто с бизнес-коннекторами вместо security-recon.

**Что это.** Реестр конкурентов, которых КЛИЕНТ САМ явно занёс (по аналогии с
:mod:`iki.partners` — не открытый скан рынка), плюс два честных источника
сигналов:

1. **Упоминания в мировых событиях** (:mod:`iki.events` — уже собираются
   контуром 24/7) — совпадение имени конкурента с границами слова, как
   :func:`iki.events.match_root`. Наводка: "конкурент X упомянут в этой
   новости", НЕ "конкурент сделал Y" — сопоставление текстовое, не проверка
   факта.
2. **Снимки публичной страницы** (сайт/прайс, который клиент сам указал) —
   хэш + число слов при каждом снимке, сравнение с предыдущим. Сигнал —
   СТРУКТУРНЫЙ ("страница изменилась, было N слов, стало M"), не утверждение,
   ЧТО изменилось (цена? товар? текст?) — это решает человек, глядя на ссылку.

Транспорт (HTTP) инъектируется вызывающим — используется тот же хардненный
``iki.integrations.transports.rest_transport`` (SSRF-защита, таймаут, лимит
размера), что и весь остальной приём внешних данных платформы; здесь не
дублируется.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote

from . import config
from .events import WorldEvent


@dataclass
class Competitor:
    """Конкурент, которого клиент сам явно занёс в реестр (мандат — как у
    :class:`iki.partners.Partner`, не открытый скан произвольного лица/компании)."""

    competitor_id: str
    name: str
    public_url: str = ""     # публичная страница для снимков; пусто = только упоминания
    notes: str = ""
    created_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {"competitor_id": self.competitor_id, "name": self.name,
                "public_url": self.public_url, "notes": self.notes,
                "created_at": self.created_at}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Competitor":
        return cls(competitor_id=d["competitor_id"], name=d["name"],
                   public_url=d.get("public_url", ""), notes=d.get("notes", ""),
                   created_at=d.get("created_at", 0.0))


class CompetitorStore:
    """Append-only NDJSON реестр конкурентов (тот же стиль, что PartnerStore)."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else (config.data_dir() / "competitors")
        self._path = self.root / "competitors.ndjson"
        self._by_id: Dict[str, Competitor] = {}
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
                if d.get("_deleted"):
                    self._by_id.pop(d["competitor_id"], None)
                    continue
                self._by_id[d["competitor_id"]] = Competitor.from_dict(d)

    def _append(self, c: Competitor) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(c.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")

    def create(self, name: str, public_url: str = "", notes: str = "",
              now: Optional[float] = None) -> Competitor:
        c = Competitor(competitor_id=uuid.uuid4().hex[:14], name=name,
                      public_url=public_url, notes=notes,
                      created_at=now if now is not None else time.time())
        self._append(c)
        self._by_id[c.competitor_id] = c
        return c

    def all(self) -> List[Competitor]:
        return sorted(self._by_id.values(), key=lambda c: c.created_at)

    def get(self, competitor_id: str) -> Optional[Competitor]:
        return self._by_id.get(competitor_id)

    def delete(self, competitor_id: str) -> bool:
        if competitor_id not in self._by_id:
            return False
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"competitor_id": competitor_id, "_deleted": True},
                               ensure_ascii=False, separators=(",", ":")) + "\n")
        del self._by_id[competitor_id]
        return True


def find_mentions(competitor: Competitor, events: List[WorldEvent]) -> List[WorldEvent]:
    """Упоминания имени конкурента в мировых событиях — наводка, не вердикт:
    текстовое совпадение с границами слова (см. iki.events.match_root), не
    проверка того, что событие действительно про эту компанию."""
    name = competitor.name.strip()
    if not name:
        return []
    pattern = re.compile(r"\b" + re.escape(name) + r"\b", re.IGNORECASE | re.UNICODE)
    return [e for e in events if pattern.search(f"{e.headline} {e.summary}")]


@dataclass
class PageSnapshot:
    """Один снимок публичной страницы конкурента — структурный отпечаток
    (хэш + число слов), НЕ полный текст (приватность/размер журнала)."""

    competitor_id: str
    fetched_at: float
    content_hash: str
    word_count: int
    excerpt: str = ""
    snapshot_id: str = ""

    def __post_init__(self) -> None:
        if not self.snapshot_id:
            self.snapshot_id = "snap_" + hashlib.sha1(
                f"{self.competitor_id}{self.fetched_at}{self.content_hash}"
                .encode("utf-8")).hexdigest()[:14]

    def to_dict(self) -> Dict[str, Any]:
        return {"snapshot_id": self.snapshot_id, "competitor_id": self.competitor_id,
                "fetched_at": self.fetched_at, "content_hash": self.content_hash,
                "word_count": self.word_count, "excerpt": self.excerpt}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PageSnapshot":
        return cls(competitor_id=d["competitor_id"], fetched_at=d["fetched_at"],
                   content_hash=d["content_hash"], word_count=d.get("word_count", 0),
                   excerpt=d.get("excerpt", ""), snapshot_id=d.get("snapshot_id", ""))


@dataclass
class PageChangeSignal:
    """Страница конкурента изменилась — СТРУКТУРНО (хэш и объём другие), не
    утверждение о ПРИЧИНЕ изменения (цена/товар/редизайн решает человек)."""

    competitor_id: str
    detected_at: float
    previous_word_count: int
    current_word_count: int
    previous_hash: str
    current_hash: str

    def to_dict(self) -> Dict[str, Any]:
        return {"competitor_id": self.competitor_id, "detected_at": self.detected_at,
                "previous_word_count": self.previous_word_count,
                "current_word_count": self.current_word_count,
                "previous_hash": self.previous_hash, "current_hash": self.current_hash,
                "word_count_delta": self.current_word_count - self.previous_word_count}


class SnapshotStore:
    """Append-only NDJSON журнал ВСЕХ снимков (история имеет значение — не
    только «текущий», как объяснено в :mod:`iki.integrations.store`)."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else (config.data_dir() / "competitors")
        self._path = self.root / "snapshots.ndjson"

    def _read(self) -> List[Dict[str, Any]]:
        if not self._path.exists():
            return []
        out = []
        with self._path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        return out

    def append(self, snap: PageSnapshot) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(snap.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")

    def history(self, competitor_id: str, limit: int = 50) -> List[PageSnapshot]:
        rows = [PageSnapshot.from_dict(d) for d in self._read()
               if d.get("competitor_id") == competitor_id]
        rows.sort(key=lambda s: s.fetched_at)
        return rows[-limit:]

    def last(self, competitor_id: str) -> Optional[PageSnapshot]:
        hist = self.history(competitor_id, limit=1)
        return hist[-1] if hist else None


class MentionStore:
    """Append-only NDJSON журнал уже замеченных упоминаний конкурента в
    мировых событиях — чтобы одно и то же событие не поднимало наводку
    повторно на каждом проходе демона (идемпотентно по (конкурент, событие))."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else (config.data_dir() / "competitors")
        self._path = self.root / "mentions.ndjson"
        self._seen: Dict[str, set] = {}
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
                self._seen.setdefault(d["competitor_id"], set()).add(d["event_id"])

    def already_seen(self, competitor_id: str, event_id: str) -> bool:
        return event_id in self._seen.get(competitor_id, ())

    def record(self, competitor_id: str, event: WorldEvent) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"competitor_id": competitor_id, "event_id": event.event_id,
                                "headline": event.headline, "ts": event.ts},
                               ensure_ascii=False, separators=(",", ":")) + "\n")
        self._seen.setdefault(competitor_id, set()).add(event.event_id)

    def recent(self, competitor_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if not self._path.exists():
            return []
        rows = []
        with self._path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if competitor_id is None or d.get("competitor_id") == competitor_id:
                    rows.append(d)
        rows.sort(key=lambda d: d.get("ts", 0))
        return rows[-limit:]


def snapshot_page(competitor: Competitor, fetch_fn, store: SnapshotStore,
                  now: Optional[float] = None) -> Optional[PageChangeSignal]:
    """Снять снимок публичной страницы конкурента, сравнить со своим же
    предыдущим снимком. ``fetch_fn`` — тот же контракт, что REST-транспорт
    остальной платформы (``url -> текст``), инъектируется (тесты/реальный
    hardened-транспорт — вызывающий решает). Нет адреса → ``None`` (нечего
    снимать, честно, не ошибка). Первый снимок конкурента → тоже ``None``
    (не с чем сравнивать, не выдуманное "изменение")."""
    url = competitor.public_url.strip()
    if not url:
        return None
    text = fetch_fn(url)
    h = hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()[:16]
    wc = len((text or "").split())
    at = now if now is not None else time.time()
    prev = store.last(competitor.competitor_id)
    store.append(PageSnapshot(competitor_id=competitor.competitor_id, fetched_at=at,
                              content_hash=h, word_count=wc, excerpt=(text or "")[:200]))
    if prev is None or prev.content_hash == h:
        return None
    return PageChangeSignal(competitor_id=competitor.competitor_id, detected_at=at,
                            previous_word_count=prev.word_count, current_word_count=wc,
                            previous_hash=prev.content_hash, current_hash=h)


def recent_signals(competitor_store: CompetitorStore, mention_store: MentionStore,
                   snapshot_store: SnapshotStore, limit: int = 50) -> List[Dict[str, Any]]:
    """Свести упоминания и изменения страниц по ВСЕМ занесённым конкурентам в
    один список сигналов той же формы, что отдаёт :class:`iki.competitors_daemon.CompetitorsDaemon`
    в реальном времени — для передачи в :func:`iki.autoscan.run_autoscan` (Фаза E:
    синтез конкурентной разведки в единую сводку рекомендаций)."""
    out: List[Dict[str, Any]] = []
    for c in competitor_store.all():
        for m in mention_store.recent(c.competitor_id):
            out.append({"type": "mention", "competitor_id": c.competitor_id,
                       "competitor_name": c.name,
                       "event": {"headline": m.get("headline", ""), "ts": m.get("ts", 0)}})
        history = snapshot_store.history(c.competitor_id)
        for prev, cur in zip(history, history[1:]):
            out.append({"type": "page_change", "competitor_id": c.competitor_id,
                       "competitor_name": c.name, "detected_at": cur.fetched_at,
                       "previous_word_count": prev.word_count,
                       "current_word_count": cur.word_count})
    out.sort(key=lambda s: s.get("event", {}).get("ts", 0) or s.get("detected_at", 0),
            reverse=True)
    return out[:limit]


#: ДВА независимых бесплатных, без API-ключа индекса новостей -- не один.
#: Один источник (Фаза D, изначальная версия) значит: если конкурент не
#: попал в индекс Google News за нужное окно (или сам Google News недоступен/
#: заблокирован в конкретной сети), обнаружение отдаёт пусто, хотя реальные
#: упоминания могли быть у второго индексатора. Bing News -- независимая
#: индексация (не зеркало Google), тот же RSS-формат <item>, тот же честный
#: контур (свободный, без ключа, is only a lead). Каждый источник
#: опрашивается и деградирует НЕЗАВИСИМО (см. discover_candidates) -- сбой
#: одного не гасит второй, та же дисциплина изоляции, что у EventsDaemon/
#: IntegrationsDaemon.
_DISCOVERY_SOURCES = (
    ("google_news", "https://news.google.com/rss/search?q={q}&hl=ru&gl=UZ&ceid=UZ:ru"),
    ("bing_news", "https://www.bing.com/news/search?q={q}&format=RSS"),
)

#: кавычки-ёлочки — надёжный сигнал именованной сущности в русской
#: журналистике (бренд/организация/компания почти всегда даются в «...»)
_QUOTED_NAME = re.compile(r"«([^»]{2,40})»")
#: связная последовательность Title-Case слов — эвристика для латиницы
#: (англоязычные заголовки), 1-4 слова подряд
_TITLECASE_RUN = re.compile(r"\b([A-Z][a-zA-Z]{1,}(?:\s+[A-Z][a-zA-Z]{1,}){0,3})\b")
#: частые заглавные слова в начале английских заголовков, которые НЕ названия
#: компаний (страны, местоимения-вопросы, общие термины) — без этого списка
#: почти каждый заголовок ложно давал бы "Trump"/"Why"/"China" кандидатом
_TITLECASE_STOPWORDS = {
    "The", "This", "That", "These", "Those", "Why", "How", "What", "When",
    "Where", "Who", "Which", "Watch", "Trump", "Biden", "Russia", "China",
    "India", "Europe", "Asia", "America", "Us", "Uk", "Eu", "Nato", "New",
    "First", "Last", "Big", "Small", "After", "Before", "Amid", "Despite",
}


@dataclass
class CompetitorCandidate:
    """Возможный конкурент, найденный поиском по отрасли/продукту клиента —
    ЛИД, требующий подтверждения человеком (см. docstring модуля), не
    подтверждённый факт. ``example_headlines`` — основание (что именно нашли),
    не вывод модели."""

    name: str
    mention_count: int
    example_headlines: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "mention_count": self.mention_count,
                "example_headlines": list(self.example_headlines)}


def _strip_gnews_source_suffix(title: str) -> str:
    """Google News всегда приписывает к заголовку `" - Издание"` в конце —
    без этого КАЖДЫЙ результат поиска ложно давал бы название СМИ
    («Kursiv Media», «BBC», «Forbes») кандидатом в конкуренты вместо реальной
    компании из текста самого заголовка. Отрезаем последнее `" - "` — заголовок
    сам по себе с таким разделителем в качестве смыслового разрыва
    встречается на практике редко, а издание — почти всегда в самом конце."""
    return title.rsplit(" - ", 1)[0] if " - " in title else title


def _clean_html(text: str) -> str:
    """Убрать HTML-теги и раскодировать сущности. ``worldnews.parse_feed``
    отдаёт заголовок/выдержку СЫРЫМИ (без разэкранирования и без снятия
    тегов — это делает потребитель). У Google News описание — это буквально
    HTML-разметка (``&lt;a href=...&gt;Заголовок&lt;/a&gt;&amp;nbsp;&lt;font&gt;Издание&lt;/font&gt;``);
    без очистки регэксы извлечения имён ловили бы обрывки разметки и повторно
    само издание из тега ``<font>``."""
    import html as _html
    unescaped = _html.unescape(text or "")
    return re.sub(r"<[^>]+>", " ", unescaped)


def _extract_candidate_names(text: str) -> List[str]:
    """Кандидаты-названия организаций из текста заголовка/выдержки — либо
    в кавычках-ёлочках (русский), либо связная Title-Case последовательность
    (английский). Эвристика, не NER-модель — намеренно (детерминированно,
    без сети/весов), поэтому результат — ЛИДЫ, а не подтверждённый список."""
    out: List[str] = []
    for m in _QUOTED_NAME.finditer(text):
        name = m.group(1).strip()
        if name and not name[0].isdigit():
            out.append(name)
    for m in _TITLECASE_RUN.finditer(text):
        name = m.group(1).strip()
        first = name.split()[0]
        if first in _TITLECASE_STOPWORDS or len(name) < 3:
            continue
        out.append(name)
    return out


def discover_candidates(query: str, fetch_fn: Optional[Callable[[str], str]] = None,
                        top_k: int = 10,
                        exclude_names: Optional[List[str]] = None
                        ) -> List[CompetitorCandidate]:
    """Найти возможных конкурентов клиента реальным бесплатным веб-поиском —
    без API-ключа, по ДВУМ независимым индексам новостей (см. ``_DISCOVERY_SOURCES``:
    Google News + Bing News — не зеркала друг друга, разные индексаторы), плюс
    тот же контур, что уже работает в :func:`iki.autoscan.live_external_provider`
    для мировых новостей. Здесь лента используется как ПОИСК по запросу (отрасль/
    продукт клиента), а не как список тем. Сбой одного индекса не гасит поиск —
    второй всё равно отдаёт лиды (см. цикл в реализации).

    **Честная граница.** Это не полный обход интернета (такого универсального,
    безопасного и бесплатного средства не существует) — это реальный, живой
    поиск по двум конкретным, бесплатным и не требующим ключа индексам
    новостей. Кандидаты — организации, чьи названия совпали с заголовками
    результатов поиска (кавычки-ёлочки в русском тексте, Title-Case в
    английском) — ЛИДЫ для подтверждения человеком перед добавлением в реестр
    отслеживания (:class:`CompetitorStore`), не проверенный список
    конкурентов. ``exclude_names`` — исключить уже отслеживаемых/само название
    клиента, чтобы не предлагать то, что уже известно."""
    q = (query or "").strip()
    if not q:
        return []
    if fetch_fn is None:
        from .integrations.transports import rest_transport
        fetch_fn = rest_transport(timeout=6.0, max_bytes=400_000)

    from .worldnews import parse_feed
    items = []
    for source_key, url_template in _DISCOVERY_SOURCES:
        url = url_template.format(q=quote(q))
        try:
            text = fetch_fn(url)
        except Exception:
            continue    # один индекс недоступен -- второй всё равно даёт лиды
        items.extend(parse_feed(text or "", source_key=source_key))
    if not items:
        return []

    exclude = {n.strip().lower() for n in (exclude_names or [])}
    exclude.add(q.lower())
    seen_case: Dict[str, str] = {}
    counts: Dict[str, int] = {}
    examples: Dict[str, List[str]] = {}
    for item in items:
        title = _strip_gnews_source_suffix(_clean_html(item.title))
        # Умышленно НЕ используем item.summary: у Google News описание -- это
        # HTML-разметка вида "<a>Заголовок</a>&nbsp;<font>Издание</font>",
        # т.е. буквально повтор заголовка + название издания без единого бита
        # новой информации. Даже после снятия тегов издание остаётся видимым
        # текстом внутри "разжатой" разметки -- и ложно всплывало бы кандидатом
        # (Norma.uz, BBC, Forbes) на КАЖДОМ запросе. Заголовка достаточно.
        names_in_item = set(_extract_candidate_names(title))
        display_title = _clean_html(item.title)      # раскодировано, издание оставлено -- контекст для человека
        for name in names_in_item:
            key = name.lower()
            if key in exclude:
                continue
            seen_case.setdefault(key, name)
            counts[key] = counts.get(key, 0) + 1
            bucket = examples.setdefault(key, [])
            if display_title not in bucket and len(bucket) < 3:
                bucket.append(display_title)

    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    return [CompetitorCandidate(name=seen_case[key], mention_count=n,
                                example_headlines=examples.get(key, []))
            for key, n in ranked[:top_k]]


__all__ = ["Competitor", "CompetitorStore", "find_mentions", "PageSnapshot",
           "PageChangeSignal", "SnapshotStore", "MentionStore", "snapshot_page",
           "recent_signals", "CompetitorCandidate", "discover_candidates"]
