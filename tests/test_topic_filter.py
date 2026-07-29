# -*- coding: utf-8 -*-
"""Фильтр релевантности новостной ленты (is_business_relevant, NewsSource.topic_filter).

Контекст: живая проверка 2026-07-26 показала, что общие/смешанные RSS-ленты
(включая раздел "business" крупного издания) несут наравне с деловыми темами
кино, спорт, отношения, wellness -- лента должна быть "по делу", не всем
подряд, что публикатор положил в фид."""

from __future__ import annotations

from iki.worldnews import NewsSource, collect_news, is_business_relevant


def test_business_headline_kept():
    assert is_business_relevant("ЦБ РУз поднял ключевую ставку на 100 б.п.") is True
    assert is_business_relevant("Инфляция за июнь выше прогноза") is True
    assert is_business_relevant("Google and Tesla shares plunge as AI spending rattles markets") is True


def test_offtopic_headline_dropped():
    assert is_business_relevant("Marvel unveils 'Ghost Rider', 'Black Panther 3' at Comic-Con") is False
    assert is_business_relevant("ADHD has rewired the workplace") is False
    assert is_business_relevant("В Кашкадарье мужчина привязал собаку к машине") is False


def test_sports_contract_not_mistaken_for_business_deal():
    """Регрессия: "контракт" ловил футбольные трансферы наравне со сделками --
    убрано из списка слов намеренно (см. worldnews.py)."""
    assert is_business_relevant(
        "Абдукодир Хусанов продлил контракт с «Манчестер Сити» до 2031 года") is False


def test_word_boundary_avoids_substring_false_positive():
    """"рынок" не должен ловить слово, где он просто подстрока чего-то другого."""
    assert is_business_relevant("Пригород готовится к параду") is False  # "рынок" тут вовсе нет
    assert is_business_relevant("выставка достижений народного хозяйства") is False  # "ставка" внутри "выставка"


def test_summary_also_checked():
    assert is_business_relevant("Открытие нового парка", "Инфляция ускорилась до 10%") is True


def test_source_default_filters():
    src = NewsSource("x", "X", "http://x")
    assert src.topic_filter is True


def test_collect_news_applies_filter_by_default():
    rss = """<?xml version="1.0"?><rss><channel>
    <item><title>Инфляция выросла до 10%</title><link>http://x/1</link></item>
    <item><title>Marvel unveils Ghost Rider at Comic-Con</title><link>http://x/2</link></item>
    </channel></rss>"""
    items = collect_news([NewsSource("x", "X", "http://x")], lambda url: rss)
    assert len(items) == 1
    assert "Инфляция" in items[0].title


def test_collect_news_skips_filter_when_source_marks_it_off():
    rss = """<?xml version="1.0"?><rss><channel>
    <item><title>Marvel unveils Ghost Rider at Comic-Con</title><link>http://x/1</link></item>
    </channel></rss>"""
    items = collect_news([NewsSource("x", "X", "http://x", topic_filter=False)],
                         lambda url: rss)
    assert len(items) == 1   # фильтр выключен явно -- проходит как есть
