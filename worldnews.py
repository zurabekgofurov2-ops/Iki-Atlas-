"""Новостной RSS-коннектор -- лента мировых/отраслевых событий (контур 24/7).

По той же схеме, что коннекторы OSINT-разведки канонического iki-platform
(regex-парсер RSS/Atom без внешних зависимостей, сеть инъецируется через
``fetch_fn`` -- офлайн-тестируемо, детерминированно) — но для обычных
новостей (ЦБ/госстат/деловые СМИ), а не бюллетеней утечек. Тот пакет
(``iki.osint``) в этот форк не переносился (часть надзорного контура
Метатрона); этот модуль самостоятельный и business-only.

Один HTTP-запрос на источник, стандартная библиотека, стандартные вызовы
``fetch_fn(url) -> str`` (внедряется вызывающим кодом -- продакшен передаёт
реальный HTTP-клиент, тесты передают фикстуру).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence

_ITEM = re.compile(r"<(?:item|entry)\b(.*?)</(?:item|entry)>", re.S | re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
_DESC = re.compile(r"<(?:description|summary|content)[^>]*>(.*?)</", re.S | re.I)
#: Atom кладёт URL в атрибут href самозакрывающегося тега (`<link href=".."/>`),
#: RSS -- в текстовое содержимое (`<link>..</link>`). Проверяются оба вида
#: отдельными регэксами -- одна попытка на оба случая давала пустые группы
#: на самозакрытой форме (было: '' вместо href на реальном Atom-фиде).
_LINK_HREF = re.compile(r'<link\b[^>]*\bhref="([^"]*)"', re.I)
_LINK_TEXT = re.compile(r"<link[^>]*>(.*?)</link>", re.S | re.I)
_DATE = re.compile(r"<(?:pubDate|published|updated|dc:date)[^>]*>(.*?)</", re.S | re.I)
_TAGS = re.compile(r"<!\[CDATA\[|\]\]>|<[^>]+>")
_WS = re.compile(r"\s+")

#: потолок находок из одной ленты за один сбор (детерминированная отсечка)
_MAX_ITEMS = 25


def _clean(s: str) -> str:
    return _WS.sub(" ", _TAGS.sub("", s or "")).strip()


@dataclass
class NewsSource:
    """Одна настроенная новостная лента."""

    key: str                    # стабильный ключ ("uz.cbu.press")
    name: str                   # человекочитаемое имя
    url: str                    # RSS/Atom feed URL
    category: str = "international"   # категория для каденции (wde/scheduler.py)
    #: Применять ли фильтр релевантности (is_business_relevant) к находкам
    #: этой ленты. По умолчанию ДА -- общие/смешанные ленты (деловые СМИ,
    #: агрегаторы) несут наравне с деловыми и посторонние темы (кино,
    #: спорт, шоу-бизнес). False -- только для источников, которые УЖЕ по
    #: своей природе однотемные (пресс-релизы центробанка и т.п.): там
    #: фильтр по ключевым словам скорее ОШИБОЧНО отбросит легитимную
    #: новость, не содержащую ни одного из слов списка, чем отсеет шум.
    topic_filter: bool = True


@dataclass
class NewsItem:
    """Одна запись из RSS/Atom-ленты."""

    source_key: str
    title: str
    summary: str = ""
    link: str = ""
    published_raw: str = ""
    fetched_at: float = field(default_factory=time.time)

    def dedup_key(self) -> str:
        """Стабильный ключ для дедупликации: источник + ссылка (или заголовок,
        если ссылки нет -- некоторые Atom-ленты кладут её в атрибут href)."""
        return f"{self.source_key}::{self.link or self.title}"

    def to_dict(self) -> dict:
        return {"source_key": self.source_key, "title": self.title,
                "summary": self.summary, "link": self.link,
                "published_raw": self.published_raw, "fetched_at": self.fetched_at}


def parse_feed(xml_text: str, source_key: str, max_items: int = _MAX_ITEMS
              ) -> List[NewsItem]:
    """RSS/Atom -> список находок. Не бросает исключений на кривой XML --
    просто не находит совпадений (репутация источника решается вызывающим
    кодом, не здесь)."""
    out: List[NewsItem] = []
    for m in list(_ITEM.finditer(xml_text or ""))[:max_items]:
        block = m.group(1)
        t = _TITLE.search(block)
        d = _DESC.search(block)
        dt = _DATE.search(block)
        href_m = _LINK_HREF.search(block)
        text_m = _LINK_TEXT.search(block)
        link = (href_m.group(1) if href_m else "") or (text_m.group(1) if text_m else "")
        out.append(NewsItem(
            source_key=source_key,
            title=_clean(t.group(1)) if t else "",
            summary=_clean(d.group(1)) if d else "",
            link=_clean(link),
            published_raw=_clean(dt.group(1)) if dt else ""))
    return [it for it in out if it.title]


#: Явный allow-list деловых/экономических тем (RU+EN, границы слова -- та же
#: защита от ложных совпадений по подстроке, что и _ROOT_KEYWORDS в events.py:
#: "рынок" не должен ловить "прирынок" и т.п.). Смешанные ленты несут наравне
#: с деловыми новостями кино/спорт/шоу-бизнес -- лента обязана быть "по делу",
#: не всем подряд, что попало в RSS агрегатора.
_BUSINESS_WORDS = [
    r"эконом\w*", r"финанс\w*", r"банк\w*", r"ставк\w*", r"инфляц\w*",
    r"рынок", r"рынк\w*", r"бизнес\w*", r"компани\w*", r"инвестиц\w*",
    r"экспорт\w*", r"импорт\w*", r"налог\w*", r"бюджет\w*", r"ввп",
    r"валют\w*", r"курс\w*", r"кредит\w*", r"торгов\w*", r"акци[а-я]*",
    r"бирж\w*", r"тариф\w*", r"цен[а-я]*", r"доход\w*", r"прибыл\w*",
    r"убыт\w*", r"санкци\w*", r"промышленност\w*", r"производств\w*",
    r"предприят\w*", r"сделк[аи]", r"ipo", r"аналитик\w*", r"ввп",
    r"econom\w*", r"financ\w*", r"\bbank\w*", r"market\w*", r"business\w*",
    r"invest\w*", r"\btrade\b", r"trading", r"tariff\w*", r"export\w*",
    r"import\w*", r"\btax\w*", r"budget\w*", r"\bgdp\b", r"currenc\w*",
    r"\brate\b", r"rates\b", r"inflation\w*", r"\bstock\w*", r"\bshare\w*",
    r"\bipo\b", r"analyst\w*", r"compan\w*", r"industr\w*", r"revenue\w*",
    r"profit\w*", r"\bloss\b", r"sanction\w*",
]
# "контракт"/"deal"/"contract" сознательно НЕ в списке: на живых лентах ловили
# в основном спортивные контракты игроков ("продлил контракт с «Манчестер
# Сити»"), а не деловые сделки -- слишком общее слово для обоих доменов сразу.
_BUSINESS_PATTERN = re.compile(r"\b(?:" + "|".join(_BUSINESS_WORDS) + r")\b",
                               re.IGNORECASE | re.UNICODE)


def is_business_relevant(title: str, summary: str = "") -> bool:
    """По делу (экономика/финансы/бизнес) или мимо кассы (кино, спорт,
    шоу-бизнес и прочее, что попадает в общие ленты СМИ наравне с деловыми
    новостями). Явный allow-list словами, не модель -- прозрачно и
    детерминировано, как и весь остальной матчинг в этом контуре."""
    return bool(_BUSINESS_PATTERN.search(f"{title} {summary}"))


def collect_news(sources: Sequence[NewsSource],
                 fetch_fn: Callable[[str], str],
                 on_error: Optional[Callable[[NewsSource, Exception], None]] = None
                 ) -> List[NewsItem]:
    """Собрать находки со всех источников. Ошибка одного источника (сеть,
    таймаут, битый ответ) не должна ронять сбор остальных -- поймана и
    передана в ``on_error`` (по умолчанию тихо пропускается, как это принято
    у остальных коннекторов широкой развёртки А4)."""
    out: List[NewsItem] = []
    for s in sources:
        try:
            xml_text = fetch_fn(s.url)
        except Exception as e:            # сеть недоступна/таймаут/DNS -- не фатально
            if on_error:
                on_error(s, e)
            continue
        items = parse_feed(xml_text, s.key)
        if s.topic_filter:
            items = [it for it in items if is_business_relevant(it.title, it.summary)]
        out.extend(items)
    return out


#: Стартовый набор — реальные, проверенные вживую RSS-ленты (не угаданные
#: пути: у каждой снят HTTP 200 + разобран реальным parse_feed() на живом
#: содержимом перед тем, как попасть сюда, см. диагностику 2026-07-26).
#: Дальнейшие ленты подключаются конфигурацией, не хардкодом -- см.
#: events_store.NewsWatchConfig.
DEFAULT_SOURCES: List[NewsSource] = [
    # ВСЕ источники фильтруются -- проверка на живых данных 2026-07-26
    # опровергла исходное допущение "деловая секция публикатора = само по
    # себе по теме": в ленте BBC "business" реально были ADHD на рабочем
    # месте, свадебное законодательство, аренда жилья с животными. Раз
    # даже "деловой" раздел крупного издания несёт постороннее -- узды
    # topic_filter=False достойна только пустая лента (её тут нет).
    NewsSource(key="uz.cbu.press", name="Центральный банк РУз — пресс-релизы",
              url="https://cbu.uz/ru/press_center/news/rss/", category="central_bank"),
    NewsSource(key="intl.bbc.business", name="BBC — деловые новости",
              url="https://feeds.bbci.co.uk/news/business/rss.xml", category="international"),
    NewsSource(key="uz.gazeta", name="Gazeta.uz — новости Узбекистана",
              url="https://www.gazeta.uz/ru/rss/", category="international"),
    NewsSource(key="intl.wsj.world", name="Dow Jones/WSJ — мировые новости",
              url="https://feeds.a.dj.com/rss/RSSWorldNews.xml", category="international"),
    NewsSource(key="intl.investing", name="Investing.com — новости фондового рынка",
              url="https://www.investing.com/rss/news_25.rss", category="analytics"),
]

__all__ = ["NewsSource", "NewsItem", "parse_feed", "collect_news", "DEFAULT_SOURCES",
           "is_business_relevant"]
