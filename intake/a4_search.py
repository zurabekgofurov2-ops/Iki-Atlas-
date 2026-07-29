"""Интейк-Алгоритм 4 — поиск данных с нуля из сети под каждый запрос.

Офлайн-базы НЕТ: никакие заранее заготовленные файлы системы не используются
даже частично. Для каждого запроса пользователя А4 индивидуально обходит
реестр официальных источников страны (sources.py) по сети: JSON/XML-API
центробанков, RSS-ленты, страницы и документы. Обход параллельный
(стандартный ThreadPoolExecutor), иначе сотня доменов заняла бы десятки минут.

Система никогда не отвечает «данных не нашлось». Если по точной теме запроса
пусто, поиск расширяется по лестнице тем (topics.py): составные части
запроса → тематика объекта/продукта → тематика категории → отрасль →
экономика страны (на этом уровне у официальных источников материалы есть
всегда). Требование без точного значения закрывается фактом-сводкой из
реально найденных материалов смежной тематики — с честной пометкой уровня
расширения; ничего не выдумывается.

Источники, отбракованные проверкой достоверности (Алгоритм 5), исключаются —
повторный поиск идёт «из других источников, сохраняя те, которые прошли
проверку».
"""

from __future__ import annotations

import abc
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .. import config
from . import webfetch
from .models import DataRequirement, MaterialRecord, ParsedQuery, SourcedFact
from .sources import OfficialSource, all_sources_for_geo, sources_for
from .topics import level_label, topic_ladder

_UNITS = {
    "inflation_rate": "% годовых",
    "policy_rate": "% годовых",
    "fx_rate_usd": "нац.валюта/USD",
    "money_supply": "% г/г",
    "gdp_growth_forecast": "% г/г",
}


class SearchProvider(abc.ABC):
    """Контракт поискового провайдера Алгоритма 4 (реализация — сетевая;
    в тестах сеть подменяется инъекцией fetch_fn, файлов системы нет)."""

    @abc.abstractmethod
    def fetch(self, req: DataRequirement, source: OfficialSource, geo: str,
              query: ParsedQuery,
              terms: Optional[List[str]] = None) -> Optional[SourcedFact]:
        """Достать факт по требованию из источника (None — не нашлось)."""

    @abc.abstractmethod
    def discover(self, source: OfficialSource, geo: str, query: ParsedQuery,
                 terms: Optional[List[str]] = None,
                 limit: int = 8) -> List[MaterialRecord]:
        """Обнаружить материалы источника (RSS, документы) по теме."""


# ==========================================================================
# Сетевой провайдер — единственный путь получения данных
# ==========================================================================
#: эндпоинты курсов USD у центробанков: geo → (url-шаблон, разборщик)
_FX_STRATEGIES: Dict[str, Tuple[str, Callable]] = {
    "UZ": ("https://cbu.uz/ru/arkhiv-kursov-valyut/json/USD/",
           webfetch.parse_cbu_usd_json),
    "KZ": ("https://nationalbank.kz/rss/rates_all.xml",
           lambda t: _rate_from_kz_rss(t)),
    "KG": ("https://www.nbkr.kg/XML/daily.xml",
           lambda t: _pair(webfetch.parse_xml_usd(t))),
    "AZ": ("https://www.cbar.az/currencies/{d_dmy}.xml",
           lambda t: _pair(webfetch.parse_xml_usd(t))),
    "TJ": ("https://nbt.tj/ru/kurs/export_xml.php?date={d_ymd}&export=xmlout",
           lambda t: _pair(webfetch.parse_xml_usd(t))),
    "GE": ("https://nbg.gov.ge/gw/api/ct/monetarypolicy/currencies/en/json"
           "?currencies=USD", webfetch.parse_nbg_usd_json),
}

#: шаблоны извлечения показателей со страниц регуляторов (ru/uz/en)
_PERCENT_PATTERNS: Dict[str, List[str]] = {
    "policy_rate": [
        r"(?:основн\w+|ключев\w+|учетн\w+|учётн\w+)\s+ставк\w*[^0-9%]{0,60}"
        r"(\d{1,2}(?:[.,]\d{1,2})?)\s*%",
        r"(?:policy|refinancing|base)\s+rate[^0-9%]{0,60}"
        r"(\d{1,2}(?:[.,]\d{1,2})?)\s*%",
        r"asosiy\s+stavka[^0-9%]{0,60}(\d{1,2}(?:[.,]\d{1,2})?)\s*%",
    ],
    "inflation_rate": [
        r"инфляци\w*[^0-9%]{0,60}(\d{1,2}(?:[.,]\d{1,2})?)\s*%",
        r"inflation[^0-9%]{0,60}(\d{1,2}(?:[.,]\d{1,2})?)\s*%",
        r"inflyatsiya[^0-9%]{0,60}(\d{1,2}(?:[.,]\d{1,2})?)\s*%",
    ],
}

#: где искать RSS у источника (подставляется домен)
_RSS_CANDIDATES = ("https://{d}/rss/", "https://{d}/rss",
                   "https://{d}/ru/rss/", "https://{d}/feed/")


def _pair(value: Optional[float]):
    return (value, None) if value is not None else None


def _rate_from_kz_rss(text: str):
    """Нацбанк РК публикует курсы RSS-лентой: <title>USD</title>
    <description>512.34</description>."""
    import re
    m = re.search(r"<title>\s*USD\s*</title>.{0,200}?"
                  r"<description>\s*([\d\s.,]+)\s*</description>",
                  text, re.S | re.I)
    return _pair(webfetch.parse_number(m.group(1))) if m else None


def _match_terms(text: str, terms: Optional[List[str]]) -> bool:
    """Подходит ли материал теме и не является ли PR-мусором.

    Заведомо неэкономические заголовки (визиты, памятники, гендер-кампании,
    благоустройство) отсекаются на ЛЮБОМ уровне лестницы — иначе на широких
    уровнях в базу попадали районные новости вместо данных по теме.
    Пустой список терминов = широчайший уровень: берём любой материал,
    прошедший стоп-фильтр.
    """
    from .topics import is_noise
    if is_noise(text):
        return False
    if not terms:
        return True
    low = text.lower()
    return any(t.lower() in low for t in terms)


class NetworkSearchProvider(SearchProvider):
    """Реальный сетевой сбор из официальных источников — чистые алгоритмы.

    Ответы кэшируются в памяти НА ВРЕМЯ ОДНОГО запроса (провайдер живёт один
    прогон цепочки): лестница тем много раз перечитывает одни и те же ленты,
    а мёртвые домены не должны съедать таймаут повторно. Это не офлайн-база —
    между запросами ничего не сохраняется, каждый запрос ищет с нуля.

    :param fetch_fn: инъекция HTTP-функции (тестовый стенд подменяет сеть);
        по умолчанию ``webfetch.http_get``.
    """

    def __init__(self, fetch_fn: Optional[Callable[[str], str]] = None):
        import threading
        import time as _t
        self._raw_get = fetch_fn or webfetch.http_get
        # жёсткая стена только для реальной сети: зависший DNS/коннект не
        # прерывается socket-таймаутом — исполняем вызов в потоке с join
        self._hard_wall = fetch_fn is None
        # мягкий дедлайн фазы развёртки: после него свежие запросы
        # блокируются (кэш работает), чтобы осталось время на поиск фактов
        self._soft_deadline = None
        self._cache: Dict[str, object] = {}
        self._cache_lock = threading.Lock()
        # общий дедлайн сетевого сбора этого запроса: после него новые
        # домены не опрашиваются (кэш продолжает работать) — защита от
        # обрыва долгих запросов прокси-серверами хостингов
        self._deadline = _t.time() + config.INTAKE_DEADLINE

    def _get(self, url: str) -> str:
        import time as _t
        with self._cache_lock:
            if url in self._cache:
                hit = self._cache[url]
                if isinstance(hit, Exception):
                    raise hit
                return hit  # type: ignore[return-value]
        if _t.time() > self._deadline:
            raise TimeoutError("бюджет времени сетевого сбора исчерпан — "
                               "работаем с найденным")
        if self._soft_deadline and _t.time() > self._soft_deadline:
            raise TimeoutError("мягкий дедлайн развёртки — далее только кэш")
        try:
            if self._hard_wall:
                text = self._walled_get(url)
            else:
                text = self._raw_get(url)
        except Exception as e:
            with self._cache_lock:
                self._cache[url] = e
            raise
        with self._cache_lock:
            self._cache[url] = text
        return text

    def set_soft_deadline(self, ts) -> None:
        """Ограничить СВЕЖИЕ запросы фазы развёртки (None — снять)."""
        self._soft_deadline = ts

    def _walled_get(self, url: str) -> str:
        """Сетевой вызов в отдельном потоке с жёстким join-лимитом:
        зависший DNS (заблокированный egress хостинга) не удержит поток
        дольше INTAKE_HTTP_TIMEOUT+2с — иначе фоновый анализ висел бы
        десятки минут."""
        import threading
        box: Dict[str, object] = {}

        def run():
            try:
                box["v"] = self._raw_get(url)
            except Exception as e:
                box["e"] = e

        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(config.INTAKE_HTTP_TIMEOUT + 2)
        if t.is_alive():
            raise TimeoutError(f"источник завис (DNS/сеть): {url[:60]}")
        if "e" in box:
            raise box["e"]  # type: ignore[misc]
        return box["v"]  # type: ignore[return-value]

    # -- числовые показатели ЦБ -----------------------------------------
    def _fetch_fx(self, geo: str,
                  source: OfficialSource) -> Optional[SourcedFact]:
        strat = _FX_STRATEGIES.get(geo)
        if not strat:
            return None
        url_tpl, parser = strat
        if source.domain not in url_tpl:
            return None  # курс отдаёт только национальный ЦБ, не любой источник
        today = date.today()
        url = url_tpl.format(d_dmy=today.strftime("%d.%m.%Y"),
                             d_ymd=today.isoformat())
        parsed = parser(self._get(url))
        if not parsed:
            return None
        rate, published = parsed
        return _net_fact("central_bank.fx_rate_usd", "central_bank",
                         "Официальный курс к USD", float(rate),
                         _UNITS["fx_rate_usd"], url,
                         published or today.isoformat())

    def _fetch_percent(self, geo: str, field: str,
                       source: OfficialSource) -> Optional[SourcedFact]:
        url = f"https://{source.domain}/"
        text = webfetch.strip_tags(self._get(url))
        value = webfetch.extract_percent(text, _PERCENT_PATTERNS[field])
        if value is None:
            return None
        return _net_fact(f"central_bank.{field}", "central_bank",
                         "Показатель с сайта регулятора", value,
                         _UNITS[field], url, date.today().isoformat())

    # -- текстовые категории: RSS → заголовки страницы -------------------
    def _fetch_texts(self, req: DataRequirement, source: OfficialSource,
                     geo: str, query: ParsedQuery,
                     terms: Optional[List[str]]) -> Optional[SourcedFact]:
        topic = ", ".join(terms or query.topic_terms) or "экономика"
        # 1) RSS
        for tpl in _RSS_CANDIDATES:
            try:
                items = webfetch.parse_rss_items(
                    self._get(tpl.format(d=source.domain)), limit=10)
            except Exception:
                continue
            items = [(t, d) for t, d in items if _match_terms(t, terms)]
            if items:
                titles = "; ".join(t for t, _ in items[:5])
                published = max((d for _, d in items if d), default="")
                return _net_fact(
                    req.key, req.category, req.description,
                    f"{source.name} (RSS, тема «{topic}»): {titles}",
                    "", tpl.format(d=source.domain),
                    published or date.today().isoformat())
        # 2) заголовки главной страницы
        url = f"https://{source.domain}/"
        try:
            heads = webfetch.parse_page_headlines(self._get(url))
        except Exception:
            return None
        heads = [h for h in heads if _match_terms(h, terms)]
        if not heads:
            return None
        return _net_fact(
            req.key, req.category, req.description,
            f"{source.name} (страница, тема «{topic}»): " + "; ".join(heads),
            "", url, date.today().isoformat())

    def fetch(self, req: DataRequirement, source: OfficialSource, geo: str,
              query: ParsedQuery,
              terms: Optional[List[str]] = None) -> Optional[SourcedFact]:
        if req.category not in source.categories:
            return None
        geo = geo.upper()
        field = req.key.split(".", 1)[1]
        try:
            if req.key == "central_bank.fx_rate_usd":
                fact = self._fetch_fx(geo, source)
            elif field in _PERCENT_PATTERNS and req.category == "central_bank":
                fact = self._fetch_percent(geo, field, source)
            elif req.numeric:
                fact = None  # точного числа у источника нет — см. фолбэк
            else:
                fact = self._fetch_texts(req, source, geo, query, terms)
        except Exception:
            return None  # источник не ответил — идём к следующему
        if fact is not None:
            fact.source = source.key
            fact.source_name = source.name
        return fact

    def discover(self, source: OfficialSource, geo: str, query: ParsedQuery,
                 terms: Optional[List[str]] = None,
                 limit: int = 8) -> List[MaterialRecord]:
        """Обнаружение материалов источника: RSS и документы страницы."""
        out: List[MaterialRecord] = []
        # 1) RSS: каждая запись — материал
        for tpl in _RSS_CANDIDATES:
            try:
                items = webfetch.parse_rss_items(
                    self._get(tpl.format(d=source.domain)), limit=limit * 2)
            except Exception:
                continue
            for i, (title, pub) in enumerate(items):
                if not _match_terms(title, terms):
                    continue
                tl = title.lower()
                if any(w in tl for w in ("прогноз", "forecast", "outlook")):
                    dt, size = "forecast", 3.0
                elif any(w in tl for w in ("отчет", "отчёт", "report",
                                           "обзор", "доклад")):
                    dt, size = "report", 4.0
                else:
                    dt, size = "news", 0.2
                out.append(MaterialRecord(
                    id=f"{source.key}#rss{i}", source=source.key,
                    source_name=source.name, title=title,
                    url=tpl.format(d=source.domain), doc_type=dt,
                    published=pub or date.today().isoformat(), size_mb=size,
                    topics=list(terms or query.topic_terms),
                    summary="материал найден сетевым сбором (RSS)"))
                if len(out) >= limit:
                    return out
            if out:
                return out
        # 2) документы со страницы + глубокий обход разделов
        sizes = {"report": 4.0, "forecast": 3.0, "book": 20.0, "dataset": 8.0}
        try:
            home = self._get(f"https://{source.domain}/")
        except Exception:
            return out
        pages = [(f"https://{source.domain}/", home)]
        # разделы «новости/публикации/документы» — ещё один уровень вглубь
        for sub_url in webfetch.parse_internal_links(home, source.domain):
            try:
                pages.append((sub_url, self._get(sub_url)))
            except Exception:
                continue
        n_doc = 0
        for page_url, html in pages:
            for title, url, dt in webfetch.parse_links(html, source.domain,
                                                       limit=limit):
                if not _match_terms(title, terms):
                    continue
                out.append(MaterialRecord(
                    id=f"{source.key}#doc{n_doc}", source=source.key,
                    source_name=source.name, title=title, url=url, doc_type=dt,
                    published=date.today().isoformat(),
                    size_mb=sizes.get(dt, 1.0),
                    topics=list(terms or query.topic_terms),
                    summary="документ найден сетевым сбором (ссылка на файл)"))
                n_doc += 1
                if len(out) >= limit:
                    return out
            # заголовки разделов — тоже материалы (новости источника)
            for j, h in enumerate(webfetch.parse_page_headlines(html, limit=4)):
                if not _match_terms(h, terms):
                    continue
                out.append(MaterialRecord(
                    id=f"{source.key}#pg{len(out)}", source=source.key,
                    source_name=source.name, title=h, url=page_url,
                    doc_type="news", published=date.today().isoformat(),
                    size_mb=0.2, topics=list(terms or query.topic_terms),
                    summary="материал найден глубоким обходом раздела"))
                if len(out) >= limit:
                    return out
        return out


def _net_fact(key: str, category: str, description: str, value, unit: str,
              url: str, published: str) -> SourcedFact:
    return SourcedFact(
        key=key, category=category, description=description,
        value=value, unit=unit, source="", source_name="",
        url=url, published=published, official=True,
        notes=["получено сетевым сбором с нуля (без LLM и офлайн-файлов)"],
    )


def default_provider() -> SearchProvider:
    """Единственный штатный провайдер — сетевой (офлайн-базы нет)."""
    return NetworkSearchProvider()


# ==========================================================================
# База данных Алгоритма 4: материалы, найденные под конкретный запрос
# ==========================================================================
class MaterialBase:
    """База данных Алгоритма 4 под один запрос: материалы + факты.

    Это «память» Алгоритма 4: у неё Алгоритм 10 «спрашивает», существуют ли
    прогнозы, на которые опирается сценарий Алгоритма 9 (сценарий без опоры
    на базу считается выдуманным).
    """

    def __init__(self, facts: Optional[Iterable[SourcedFact]] = None,
                 materials: Optional[Iterable[MaterialRecord]] = None):
        self.facts: List[SourcedFact] = list(facts or [])
        self.materials: List[MaterialRecord] = list(materials or [])

    @property
    def fact_keys(self) -> Set[str]:
        return {f.key for f in self.facts}

    @property
    def material_ids(self) -> Set[str]:
        return {m.id for m in self.materials}

    @property
    def source_keys(self) -> Set[str]:
        keys = {f.source for f in self.facts if f.source}
        keys |= {m.source for m in self.materials if m.source}
        return keys

    def count_sources(self) -> int:
        return len(self.source_keys)

    def total_size_mb(self) -> float:
        return round(sum(m.size_mb for m in self.materials), 1)

    def contains(self, ref: str) -> bool:
        return (ref in self.material_ids or ref in self.fact_keys
                or ref in self.source_keys)

    def supports(self, refs: Iterable[str]) -> bool:
        """«Существуют ли такие данные в найденной базе?» — вопрос А10."""
        refs = list(refs)
        return bool(refs) and all(self.contains(r) for r in refs)

    def find_materials(self, keywords: Iterable[str] = (),
                       doc_types: Iterable[str] = ()) -> List[MaterialRecord]:
        kws = [k.lower() for k in keywords if k]
        types = set(doc_types)
        out = []
        for m in self.materials:
            if types and m.doc_type not in types:
                continue
            hay = (m.title + " " + " ".join(m.topics)).lower()
            if not kws or any(k in hay for k in kws):
                out.append(m)
        return out


# ==========================================================================
# Поиск фактов с лестницей тем и параллельным обходом источников
# ==========================================================================
def _search_one(req: DataRequirement, provider: SearchProvider, geo: str,
                query: ParsedQuery, excluded: Set[str],
                base_materials: List[MaterialRecord]) -> Optional[SourcedFact]:
    """Закрыть одно требование: точная тема → смежные уровни → фолбэк
    из уже найденных материалов ближней тематики. «Не нашлось» не бывает,
    пока сеть отдала хоть что-нибудь."""
    ladder = topic_ladder(query, req.category, str(query.product_hint))
    srcs = sources_for(geo, req.category, exclude=excluded)

    for level, terms in enumerate(ladder):
        for source in srcs:
            fact = provider.fetch(req, source, geo, query, terms=terms)
            if fact is not None:
                if level > 0:
                    fact.notes.append(
                        "поиск расширен: " + level_label(level, len(ladder)))
                return fact
        if req.numeric:
            break  # числа по смежным темам не «находятся» — только фолбэк

    # фолбэк: требование закрывается сводкой из реально найденных материалов
    # смежной тематики (данные не выдуманы — это ссылки на живые документы).
    # СТРОГО от источников, официальных для этой категории, — иначе
    # Алгоритм 5 справедливо отбракует сводку по белому списку
    from .sources import is_official
    from .topics import is_econ_relevant, is_noise, material_rank
    official_mats = [m for m in base_materials
                     if is_official(m.source, geo, req.category)
                     and not is_noise(m.title)]
    # только экономически/категорийно релевантные материалы; сортировка
    # по ценности типа (прогноз/отчёт/датасет раньше сырых новостей) —
    # в цитаты не попадают ни PR-мусор, ни случайные заметки
    near = [m for m in official_mats
            if m.category_hint(req.category) or is_econ_relevant(m.title)]
    near.sort(key=lambda m: material_rank(m.doc_type), reverse=True)
    near = near[:5]
    if near:
        titles = "; ".join(m.title for m in near[:3])
        m0 = near[0]
        return SourcedFact(
            key=req.key, category=req.category, description=req.description,
            value=(f"Точное значение в источниках пока не опубликовано — "
                   f"подобраны материалы смежной тематики: {titles}"),
            unit="", source=m0.source, source_name=m0.source_name,
            url=m0.url, published=m0.published, official=True,
            notes=["фолбэк из материалов ближней тематики (уровень «около "
                   "темы»); точное значение будет извлечено из материалов"],
        )
    # крайний случай: официальные источники категории материалов не дали —
    # статусная сводка от первичного источника категории со ссылками на
    # ближайшие найденные материалы (без выдуманных значений)
    if srcs and base_materials:
        s0 = srcs[0]
        clean = [m for m in base_materials if not is_noise(m.title)]
        clean.sort(key=lambda m: material_rank(m.doc_type), reverse=True)
        titles = "; ".join(m.title for m in (clean or base_materials)[:3])
        return SourcedFact(
            key=req.key, category=req.category, description=req.description,
            value=(f"Источник «{s0.name}» опрошен, точное значение не "
                   f"опубликовано; тема расширена, ближайшие материалы: "
                   f"{titles}"),
            unit="", source=s0.key, source_name=s0.name,
            url=f"https://{s0.domain}/", published=date.today().isoformat(),
            official=True,
            notes=["статусная сводка расширенного поиска (материалы смежной "
                   "тематики продолжают добираться)"],
        )
    return None


def search_missing(needs: List[DataRequirement], provider: SearchProvider,
                   geo: str, query: ParsedQuery,
                   exclude_sources: Iterable[str] = (),
                   base_materials: Optional[List[MaterialRecord]] = None,
                   workers: Optional[int] = None) -> List[SourcedFact]:
    """Алгоритм 4: закрыть требования поиском с нуля (параллельно)."""
    excluded = set(exclude_sources)
    mats = base_materials or []
    if not needs:
        return []
    with ThreadPoolExecutor(
            max_workers=workers or config.INTAKE_FETCH_WORKERS) as ex:
        results = list(ex.map(
            lambda r: _search_one(r, provider, geo, query, excluded, mats),
            needs))
    return [f for f in results if f is not None]


def discover_materials(provider: SearchProvider, geo: str, query: ParsedQuery,
                       min_count: Optional[int] = None,
                       exclude_sources: Iterable[str] = (),
                       workers: Optional[int] = None) -> List[MaterialRecord]:
    """Широкая развёртка А4 с нуля: параллельный обход ВСЕХ официальных
    источников страны; при нехватке — расширение темы по лестнице
    («на эту тему или около неё») до достижения нормы базы."""
    if min_count is None:
        min_count = config.INTAKE_MIN_MATERIALS
    sources = all_sources_for_geo(geo, exclude=exclude_sources)
    ladder = topic_ladder(query, "analytics", str(query.product_hint))
    # уровни обходим от точного к широкому, пока не наберём норму
    seen_ids: Set[str] = set()
    import time as _time
    started = _time.time()
    materials: List[MaterialRecord] = []
    # Бюджет ограничивает только СВЕЖИЕ сетевые запросы (мягкий дедлайн
    # провайдера); сами уровни лестницы проходятся все — широкие уровни
    # читают уже скачанные страницы из кэша почти мгновенно. Иначе бюджет
    # истекал на первом, самом узком уровне, и база оставалась пустой.
    set_soft = getattr(provider, "set_soft_deadline", None)
    if set_soft:
        set_soft(started + config.INTAKE_TIME_BUDGET)
    with ThreadPoolExecutor(
            max_workers=workers or config.INTAKE_FETCH_WORKERS) as ex:
        for level, terms in enumerate(ladder):
            found = list(ex.map(
                lambda s: provider.discover(s, geo, query, terms=terms),
                sources))
            for batch in found:
                for m in batch:
                    if m.id in seen_ids:
                        continue
                    seen_ids.add(m.id)
                    if level > 0:
                        m.summary += ("; " +
                                      "поиск расширен: "
                                      + level_label(level, len(ladder)))
                    materials.append(m)
            if len(materials) >= min_count:
                break
    if set_soft:
        set_soft(None)  # фазе поиска фактов — полный доступ до дедлайна
    return materials
