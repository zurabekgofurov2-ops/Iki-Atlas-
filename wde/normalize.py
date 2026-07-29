"""Normalizer (модуль 8) — сырьё → машинные нормализованные записи.

Транспортно-независимое извлечение: приводит числа к базовым единицам
(проценты → доли, запятая-разделитель → точка), собирает факты по стабильным
ключам (``central_bank.policy_rate`` и т.п.) и текстовые единицы из лент.
Экстракторы подключаются по категории (композиция, без наследования); новый
источник данных = новый экстрактор без переработки ядра. Детерминированно.
"""

from __future__ import annotations

import re
from typing import Callable, Dict, List

from .model import FetchResult, NormalizedRecord, RawRecord

# ---- утилиты разбора чисел -------------------------------------------------
_PCT_RATE = re.compile(r"ставк[аи][^0-9]{0,20}?(\d{1,3}(?:[.,]\d+)?)\s*%", re.I)
_PCT_INFL = re.compile(r"инфляц[а-я]*[^0-9]{0,20}?(\d{1,3}(?:[.,]\d+)?)\s*%", re.I)
_RSS_TITLE = re.compile(r"<title>(.*?)</title>", re.S | re.I)

# курс USD — ЯКОРИМСЯ к коду валюты USD (ленты ЦБ многовалютны; иначе под
# fx_rate_usd попадёт чужой первый <Value>/Rate)
_USD_PATTERNS = [
    re.compile(r'"Ccy"\s*:\s*"USD".*?"Rate"\s*:\s*"?([\d.,\s]+?)"?[,}]', re.S | re.I),
    re.compile(r'"code"\s*:\s*"USD".*?"rate"\s*:\s*"?([\d.,\s]+?)"?[,}]', re.S | re.I),
    re.compile(r'ISOCode\s*=\s*"USD".*?<Value>\s*([\d.,\s]+?)\s*</Value>', re.S | re.I),
    re.compile(r'<CharCode>\s*USD\s*</CharCode>.*?<Value>\s*([\d.,\s]+?)\s*</Value>', re.S | re.I),
    re.compile(r'<title>\s*USD\s*</title>\s*<description>\s*([\d.,\s]+?)\s*</description>', re.S | re.I),
]


def _num(s: str) -> float:
    """Разбор числа с учётом разделителей тысяч и локали (детерминированно).

    «13,5»->13.5, «1 234,5»->1234.5, «1,234.56»->1234.56, «1.234,56»->1234.56.
    Последний по позиции разделитель считается десятичным.
    """
    s = "".join(ch for ch in s if not ch.isspace())
    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    return float(s)


def _extract_usd(text: str):
    """Курс USD, привязанный к коду валюты USD (None, если не найден)."""
    for pat in _USD_PATTERNS:
        m = pat.search(text)
        if m:
            try:
                return _num(m.group(1))
            except ValueError:
                continue
    return None


# ---- экстракторы по категориям --------------------------------------------
def _extract_central_bank(raw: RawRecord) -> List[NormalizedRecord]:
    out: List[NormalizedRecord] = []
    text = raw.content

    m = _PCT_RATE.search(text)
    if m:
        out.append(NormalizedRecord(
            key="central_bank.policy_rate", kind="numeric",
            category="central_bank", source_key=raw.source_key,
            value=round(_num(m.group(1)) / 100.0, 6), unit="fraction",
            url=raw.url, raw_id=raw.id).with_id())
    m = _PCT_INFL.search(text)
    if m:
        out.append(NormalizedRecord(
            key="central_bank.inflation_rate", kind="numeric",
            category="central_bank", source_key=raw.source_key,
            value=round(_num(m.group(1)) / 100.0, 6), unit="fraction",
            url=raw.url, raw_id=raw.id).with_id())
    # курс USD из xml/json ленты ЦБ — привязка к коду USD (не первый попавшийся)
    usd = _extract_usd(text)
    if usd is not None:
        out.append(NormalizedRecord(
            key="central_bank.fx_rate_usd", kind="numeric",
            category="central_bank", source_key=raw.source_key,
            value=round(usd, 4), unit="local/USD",
            url=raw.url, raw_id=raw.id).with_id())
    return out


def _extract_feed(raw: RawRecord) -> List[NormalizedRecord]:
    """Заголовки лент/порталов как текстовые единицы (аналитика, законы, ...)."""
    titles = [t.strip() for t in _RSS_TITLE.findall(raw.content) if t.strip()]
    out = []
    for i, t in enumerate(titles[:20]):
        out.append(NormalizedRecord(
            key=f"{raw.category}.{raw.source_key}.item.{i}", kind="text",
            category=raw.category, source_key=raw.source_key, value=t,
            url=raw.url, raw_id=raw.id).with_id())      # ключ уникален по источнику
    return out


_EXTRACTORS: Dict[str, Callable[[RawRecord], List[NormalizedRecord]]] = {
    "central_bank": _extract_central_bank,
}


class Normalizer:
    """Приведение сырья к машинному виду набором экстракторов по категориям."""

    def __init__(self, extractors: Dict[str, Callable] = None):
        self._extractors = dict(_EXTRACTORS)
        if extractors:
            self._extractors.update(extractors)

    def to_raw(self, results: List[FetchResult], category_by_source: Dict[str, str]
               ) -> List[RawRecord]:
        """Успешные FetchResult → иммутабельные RawRecord (с контент-хэшами)."""
        out = []
        for r in results:
            if not r.ok:
                continue
            out.append(RawRecord(
                source_key=r.source_key, url=r.url,
                category=category_by_source.get(r.source_key, "international"),
                content=r.content, content_type=r.content_type,
                fetched_at=r.fetched_at).with_id())
        return out

    def normalize(self, raw_records: List[RawRecord]) -> List[NormalizedRecord]:
        out: List[NormalizedRecord] = []
        for raw in raw_records:
            extractor = self._extractors.get(raw.category)
            if extractor is not None:
                out.extend(extractor(raw))
            else:
                out.extend(_extract_feed(raw))   # общий фолбэк: тексты ленты
        return out
