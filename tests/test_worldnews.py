# -*- coding: utf-8 -*-
"""Новостной RSS-коннектор -- офлайн, детерминированно (fetch_fn инъецируется,
как у остальных коннекторов широкой развёртки А4)."""

from __future__ import annotations

from iki.worldnews import NewsSource, collect_news, parse_feed

_SAMPLE_RSS = """<?xml version="1.0"?>
<rss><channel>
<item><title>ЦБ РУз поднял ключевую ставку на 100 б.п.</title>
<link>https://cbu.uz/ru/press/1</link>
<pubDate>Sun, 26 Jul 2026 09:14:00 +0500</pubDate>
<description>Ставка повышена до 15,0% годовых.</description></item>
<item><title><![CDATA[Инфляция за июнь: 9,8% г/г]]></title>
<link>https://cbu.uz/ru/press/2</link>
<pubDate>Sat, 25 Jul 2026 08:00:00 +0500</pubDate>
<description>Выше прогноза на 0,6 п.п.</description></item>
</channel></rss>"""

_SAMPLE_ATOM = """<?xml version="1.0"?>
<feed><entry><title>Обновление законодательства</title>
<link href="https://lex.uz/docs/123"/>
<updated>2026-07-26T09:00:00Z</updated>
<summary>Новая редакция закона.</summary></entry></feed>"""

_MALFORMED = "<html><body>not really rss, no items here</body></html>"


def test_parse_rss_extracts_items_in_order():
    items = parse_feed(_SAMPLE_RSS, "uz.cbu.press")
    assert len(items) == 2
    assert items[0].title == "ЦБ РУз поднял ключевую ставку на 100 б.п."
    assert items[0].link == "https://cbu.uz/ru/press/1"
    assert "15,0%" in items[0].summary
    assert items[0].source_key == "uz.cbu.press"


def test_parse_strips_cdata_and_tags():
    items = parse_feed(_SAMPLE_RSS, "uz.cbu.press")
    assert items[1].title == "Инфляция за июнь: 9,8% г/г"


def test_parse_atom_feed_with_href_link():
    items = parse_feed(_SAMPLE_ATOM, "uz.lex")
    assert len(items) == 1
    assert items[0].link == "https://lex.uz/docs/123"
    assert items[0].title == "Обновление законодательства"


def test_malformed_feed_returns_empty_not_raises():
    assert parse_feed(_MALFORMED, "x") == []
    assert parse_feed("", "x") == []
    assert parse_feed(None, "x") == []


def test_dedup_key_stable_per_source_and_link():
    items = parse_feed(_SAMPLE_RSS, "uz.cbu.press")
    assert items[0].dedup_key() != items[1].dedup_key()
    items2 = parse_feed(_SAMPLE_RSS, "uz.cbu.press")
    assert items[0].dedup_key() == items2[0].dedup_key()


def test_collect_news_merges_multiple_sources():
    # topic_filter=False на "b": этот тест проверяет слияние источников, не
    # фильтр релевантности (см. test_topic_filter.py) -- заметка про
    # законодательство не задета словами _BUSINESS_WORDS нарочно, чтобы
    # смена списка слов не роняла тест не по адресу.
    sources = [NewsSource("a", "A", "http://a"),
              NewsSource("b", "B", "http://b", topic_filter=False)]
    fixtures = {"http://a": _SAMPLE_RSS, "http://b": _SAMPLE_ATOM}
    items = collect_news(sources, lambda url: fixtures[url])
    assert len(items) == 3
    assert {it.source_key for it in items} == {"a", "b"}


def test_collect_news_one_source_failing_does_not_break_others():
    sources = [NewsSource("bad", "Bad", "http://bad"), NewsSource("ok", "Ok", "http://ok")]
    def fetch(url):
        if url == "http://bad":
            raise TimeoutError("no route to host")
        return _SAMPLE_RSS
    errors = []
    items = collect_news(sources, fetch, on_error=lambda s, e: errors.append((s.key, str(e))))
    assert len(items) == 2   # только из "ok"
    assert errors and errors[0][0] == "bad"
