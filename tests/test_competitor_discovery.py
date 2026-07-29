# -*- coding: utf-8 -*-
"""Автоматическое обнаружение конкурентов через реальный бесплатный веб-поиск
(Google News RSS search, без API-ключа) — iki.competitors.discover_candidates.
Кандидаты — ЛИДЫ (основаны на реальных найденных заголовках), не вердикт;
подтверждение остаётся за человеком (см. модульный docstring)."""

from __future__ import annotations

from iki.competitors import CompetitorCandidate, discover_candidates

_RSS = """<rss><channel>
<item><title>«Ромашка» снизила цены на 10%</title>
<link>https://example.com/1</link><description>Компания «Ромашка» объявила о скидках</description></item>
<item><title>«Ромашка» открыла новый магазин в Ташкенте</title>
<link>https://example.com/2</link><description></description></item>
<item><title>Acme Corp launches new product line</title>
<link>https://example.com/3</link><description>Acme Corp expands into Central Asia</description></item>
<item><title>Why is the market shifting today?</title>
<link>https://example.com/4</link><description>Trump comments on trade policy</description></item>
</channel></rss>"""

#: заголовки в РЕАЛЬНОМ формате Google News -- с припиской " - Издание" в
#: конце (регрессия: раньше эвристика ложно предлагала само издание как
#: "конкурента", см. _strip_gnews_source_suffix)
_RSS_WITH_SOURCE_SUFFIX = """<rss><channel>
<item><title>Узбекистан отказывается от экспорта хлопка - Kursiv Media Казахстан</title>
<link>https://example.com/1</link><description></description></item>
<item><title>«Глобус» открыл новый цех по переработке хлопка - UzDaily.uz</title>
<link>https://example.com/2</link><description>Компания «Глобус» инвестировала в производство</description></item>
</channel></rss>"""

#: РЕАЛЬНЫЙ формат <description> в Google News -- это HTML-разметка,
#: экранированная как текст (сущности &lt;/&gt;/&amp;), с изданием в <font>
#: (регрессия: без раскодирования и снятия тегов "Norma" из <font>Norma.uz</font>
#: ложно предлагалось конкурентом на каждом запросе)
_RSS_GNEWS_HTML_DESCRIPTION = """<rss><channel>
<item><title>Компания «Глобус» инвестировала в переработку хлопка - Norma.uz</title>
<link>https://example.com/1</link>
<description>&lt;a href="https://example.com/1" target="_blank"&gt;Компания «Глобус» инвестировала в переработку хлопка&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font color="#6f6f6f"&gt;Norma.uz&lt;/font&gt;</description>
</item>
</channel></rss>"""


def test_finds_quoted_russian_names_ranked_by_frequency():
    # discover_candidates опрашивает ДВА независимых источника (см.
    # _DISCOVERY_SOURCES) -- один и тот же fetch_fn отвечает на оба URL тем же
    # RSS, поэтому каждое упоминание считается дважды (реально с двух разных
    # индексов); example_headlines капается на уникальные заголовки и не растёт.
    cands = discover_candidates("розничная торговля", fetch_fn=lambda url: _RSS)
    names = [c.name for c in cands]
    assert "Ромашка" in names
    romashka = next(c for c in cands if c.name == "Ромашка")
    assert romashka.mention_count == 4
    assert len(romashka.example_headlines) == 2


def test_finds_titlecase_english_names():
    cands = discover_candidates("retail", fetch_fn=lambda url: _RSS)
    names = [c.name for c in cands]
    assert "Acme Corp" in names


def test_stopwords_are_not_candidates():
    cands = discover_candidates("retail", fetch_fn=lambda url: _RSS)
    names = {c.name for c in cands}
    assert "Why" not in names and "Trump" not in names and "The" not in names


def test_excludes_client_query_and_given_names():
    cands = discover_candidates("Ромашка", fetch_fn=lambda url: _RSS,
                                exclude_names=["Acme Corp"])
    names = {c.name for c in cands}
    assert "Ромашка" not in names          # сам запрос не предлагается себе же
    assert "Acme Corp" not in names        # явно исключённое имя (уже отслеживается)


def test_empty_query_returns_empty_list():
    assert discover_candidates("", fetch_fn=lambda url: _RSS) == []


def test_network_failure_is_honest_empty_not_error():
    def boom(url):
        raise TimeoutError()
    assert discover_candidates("retail", fetch_fn=boom) == []


def test_respects_top_k():
    cands = discover_candidates("test", fetch_fn=lambda url: _RSS, top_k=1)
    assert len(cands) == 1


def test_candidate_to_dict_shape():
    c = CompetitorCandidate(name="X", mention_count=3, example_headlines=["a", "b"])
    d = c.to_dict()
    assert d == {"name": "X", "mention_count": 3, "example_headlines": ["a", "b"]}


def test_gnews_source_suffix_not_mistaken_for_competitor():
    """Регрессия: Google News приписывает `" - Издание"` к каждому заголовку --
    без отреза издание («Kursiv Media Казахстан», «UzDaily.uz») ложно
    предлагалось бы конкурентом на КАЖДОМ запросе, вместо реальной компании
    из текста самого заголовка."""
    cands = discover_candidates("хлопок", fetch_fn=lambda url: _RSS_WITH_SOURCE_SUFFIX)
    names = {c.name for c in cands}
    assert "Kursiv Media Казахстан" not in names
    assert "UzDaily.uz" not in names
    assert "Глобус" in names


def test_example_headlines_keep_original_title_with_source():
    """Пример заголовка для человека — исходный текст (с изданием), это
    полезный контекст; отрезаем издание только для самой эвристики извлечения."""
    cands = discover_candidates("хлопок", fetch_fn=lambda url: _RSS_WITH_SOURCE_SUFFIX)
    globus = next(c for c in cands if c.name == "Глобус")
    assert any("UzDaily.uz" in h for h in globus.example_headlines)


def test_gnews_html_description_does_not_leak_source_as_candidate():
    """Регрессия: <description> у Google News — экранированная HTML-разметка
    (<a>Заголовок</a>&nbsp;<font>Издание</font>). Без раскодирования сущностей
    и снятия тегов текст издания из <font> утекал бы в извлечение имён как
    отдельный "конкурент" (напр. "Norma.uz" или обрывки тега "Font")."""
    cands = discover_candidates("хлопок", fetch_fn=lambda url: _RSS_GNEWS_HTML_DESCRIPTION)
    names = {c.name for c in cands}
    assert "Norma" not in names and "Norma.uz" not in names and "Font" not in names
    assert "Глобус" in names


# ------------------------------------------------- два независимых источника
_RSS_BING_ONLY = """<rss><channel>
<item><title>«Экобизнес» запустил линию переработки</title>
<link>https://example.com/9</link><description></description></item>
</channel></rss>"""


def test_both_sources_are_queried_and_aggregated():
    """Оба индекса (Google News + Bing News) реально опрашиваются -- разные
    URL получают разный fetch_fn-ответ, оба вклада попадают в один список
    кандидатов (не только первый источник, не только последний)."""
    def fetch(url):
        if "bing.com" in url:
            return _RSS_BING_ONLY
        return _RSS
    cands = discover_candidates("розничная торговля", fetch_fn=fetch)
    names = {c.name for c in cands}
    assert "Ромашка" in names          # из Google News
    assert "Экобизнес" in names        # из Bing News -- не потерялось


def test_one_source_failing_does_not_zero_out_the_other():
    """Сбой ОДНОГО индекса (недоступен/заблокирован в сети клиента) не должен
    гасить обнаружение целиком -- второй источник всё равно даёт лиды (та же
    дисциплина изоляции сбоев, что у EventsDaemon/IntegrationsDaemon)."""
    def fetch(url):
        if "bing.com" in url:
            raise TimeoutError("Bing недоступен")
        return _RSS
    cands = discover_candidates("розничная торговля", fetch_fn=fetch)
    names = {c.name for c in cands}
    assert "Ромашка" in names          # Google News всё равно отработал


def test_both_sources_failing_is_honest_empty_not_error():
    def boom(url):
        raise TimeoutError()
    assert discover_candidates("retail", fetch_fn=boom) == []
