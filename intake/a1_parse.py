"""Интейк-Алгоритм 1 — разбор запроса пользователя.

Разделяет текст запроса на предложения и слова, нормализует их и переводит в
машинное представление (``ParsedQuery.machine_query``). Словарь намерений,
объектов и величин — общий для всей платформы (``iki/nlu.py``): 16 намерений
(цены, запуск/закрытие, экспансия, штат, инвестиции, маркетинг, экспорт…),
12 объектов действия, величины в любой форме («на 10%», «в 2 раза», «вдвое»,
«на треть», «до 15%», «5–10%», «2 п.п.»), отрицания («не поднимать»),
вопросные формы («стоит ли…»), базовые английские и узбекские термины.

Гарантия тотальности: разбор не бросает исключений и на ЛЮБОЙ вход выдаёт
валидное машинное представление; чего понять не удалось — фиксируется в
``clarifications`` (уточняющие вопросы пользователю), а сценарная часть
(Алгоритм 9) при неизвестной величине строит зондирующую сетку ±5–15%.
Полностью детерминирован, без LLM.
"""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from .. import nlu
from .models import ParsedQuery

# --------------------------------------------------------------------------
# Локальные словари (продукты платформы и географии)
# --------------------------------------------------------------------------
#: слова запроса → ключ продукта из engine/products.py
_PRODUCT_HINTS: List[Tuple[str, Tuple[str, ...]]] = [
    ("mortgage", ("ипотек", "жиль", "квартир", "дом", "mortgage")),
    ("microloan", ("микрозайм", "микрозаём", "микрозаем", "мфо", "microloan")),
    ("consumer_credit", ("кредит", "займ", "заем", "рассроч", "credit",
                         "loan", "kredit")),
    ("deposit", ("депозит", "вклад", "сбережен", "deposit", "omonat")),
    ("term_life", ("жизн",)),  # уточняется страховым контекстом ниже
    ("health_insurance", ("медицин", "здоров", "health")),
    ("goods_luxury", ("люкс", "премиум", "роскош", "luxury")),
    ("goods_necessity", ("продовольств", "необходимост", "хлеб", "молок",
                         "лекарств")),
    ("goods_normal", ("товар", "product", "mahsulot", "пиво", "пива",
                      "пивн", "алкогол", "вино", "водк", "напит",
                      "лимонад", "сок", "кола", "ресторан", "кафе",
                      "парк")),
]

#: упоминание города/области Узбекистана → ключ региона популяции
_REGION_HINTS: List[Tuple[str, Tuple[str, ...]]] = [
    ("Tashkent", ("ташкент",)),
    ("Samarkand", ("самарканд",)),
    ("Fergana", ("фергана", "фергане", "фергану")),
    ("Andijan", ("андижан",)),
    ("Namangan", ("наманган",)),
    ("Bukhara", ("бухар",)),
    ("Khorezm", ("хорезм", "ургенч", "хива")),
    ("Kashkadarya", ("кашкадар", "карши")),
    ("Surkhandarya", ("сурхандар", "термез")),
    ("Navoi", ("навои", "наваи", "зарафшан")),
    ("Jizzakh", ("джизак", "жиззах")),
    ("Syrdarya", ("сырдар", "гулистан")),
    ("Karakalpakstan", ("каракалпак", "нукус")),
]

#: упоминание страны в тексте → код (включая заблокированные — гейт отсечёт)
_GEO_HINTS: List[Tuple[str, Tuple[str, ...]]] = [
    ("UZ", ("узбекистан", "узбекск", "ташкент", "uzbekistan", "toshkent")),
    ("KZ", ("казахстан", "казахск", "алматы", "астан", "kazakhstan")),
    ("TJ", ("таджикистан", "таджикск", "душанбе", "tajikistan")),
    ("KG", ("киргиз", "кыргыз", "бишкек", "kyrgyz")),
    ("AZ", ("азербайджан", "баку", "azerbaijan", "baku")),
    ("GE", ("грузи", "тбилиси", "georgia", "tbilisi")),
    ("RU", ("росси", "российск", "москв", "russia")),
    ("CN", ("китай", "китайск", "кнр", "china")),
    ("IR", ("иран", "иранск", "iran")),
]

#: служебные слова, не несущие тематики
_STOPWORDS = {
    "и", "а", "но", "или", "не", "ни", "на", "в", "во", "с", "со", "по", "к",
    "ко", "у", "о", "об", "от", "до", "из", "за", "для", "при", "без", "под",
    "над", "же", "ли", "бы", "то", "это", "этот", "эта", "эти", "тот", "та",
    "мы", "вы", "я", "он", "она", "они", "оно", "наш", "ваш", "мой", "свой",
    "что", "как", "если", "чтобы", "также", "так", "уже", "ещё", "еще", "б",
    "хотим", "хочу", "хотел", "хотела", "нужно", "надо", "можно", "давайте",
    "планируем", "планирую", "собираемся", "будем", "будет", "стоит",
    "the", "a", "an", "to", "of", "in", "we", "our", "is", "are",
}

_AMOUNT_RE = re.compile(
    r"(\d[\d\s]*(?:[.,]\d+)?)\s*(млрд|млн|тыс)?\.?\s*"
    r"(сум|тенге|сомони|лари|манат|долл|usd|\$|so'm|som)",
    re.IGNORECASE,
)
_AMOUNT_MULT = {"тыс": 1e3, "млн": 1e6, "млрд": 1e9}


def split_sentences(text: str) -> List[str]:
    """Разделить запрос на предложения (точки внутри чисел не рвут фразу)."""
    parts = re.split(r"(?<!\d)[.!?;]+(?!\d)|\n+", text or "")
    return [p.strip() for p in parts if p and p.strip()]


def split_words(sentence: str) -> List[str]:
    """Разделить предложение на слова (нижний регистр, без пунктуации)."""
    return nlu.tokenize(sentence)


def _match_first(words: List[str],
                 table: List[Tuple[str, Tuple[str, ...]]]) -> str:
    for label, prefixes in table:
        for w in words:
            if any(w.startswith(p) for p in prefixes):
                return label
    return ""


def _refine_product(product: str, words: List[str]) -> str:
    """Страховой контекст уточняет «жизнь» до term_life, иначе сбрасывает."""
    insurance_ctx = any(w.startswith(("страхов", "полис", "такафул",
                                      "insurance", "sug'urta"))
                        for w in words)
    if product == "term_life" and not insurance_ctx:
        return ""
    if insurance_ctx and product in ("", "goods_normal"):
        return "health_insurance" if any(
            w.startswith(("медицин", "здоров", "health")) for w in words) \
            else "term_life"
    return product


def parse_query(text: str) -> ParsedQuery:
    """Алгоритм 1: запрос пользователя → машинное представление намерения.

    Не бросает исключений: любой текст (пустой, иноязычный, без глаголов)
    разбирается в валидную структуру; непонятое — в ``clarifications``.
    """
    text = text or ""
    sentences = split_sentences(text)
    words_by_sentence = [split_words(s) for s in sentences]
    flat = [w for ws in words_by_sentence for w in ws]

    keywords = [w for w in flat
                if w not in _STOPWORDS and not w[0].isdigit() and len(w) > 2]

    # общий NLU-разбор: намерение, объект, направление, величина, флаги
    sem: Dict[str, object] = nlu.analyze(text)

    product = _refine_product(_match_first(flat, _PRODUCT_HINTS), flat)
    geo_hint = _match_first(flat, _GEO_HINTS)
    region_hint = _match_first(flat, _REGION_HINTS)

    # абсолютные суммы («25 млн сум», «120 тыс тенге»)
    amounts: List[float] = []
    for m in _AMOUNT_RE.finditer(text):
        base = float(m.group(1).replace(" ", "").replace(",", "."))
        mult = _AMOUNT_MULT.get((m.group(2) or "").lower(), 1.0)
        amounts.append(base * mult)

    # тематика для поиска новостей/аналитики: значимые слова без повторов
    seen: Dict[str, bool] = {}
    topic_terms = []
    for w in keywords:
        if w not in seen:
            seen[w] = True
            topic_terms.append(w)
    topic_terms = topic_terms[:6]

    return ParsedQuery(
        raw_text=text,
        sentences=sentences,
        words=words_by_sentence,
        keywords=keywords,
        intent=str(sem["intent"]),
        intent_secondary=list(sem["intent_secondary"]),
        direction=float(sem["direction"]),
        magnitude_pct=float(sem["magnitude"]),
        magnitude_kind=str(sem["magnitude_kind"]),
        negated=bool(sem["negated"]),
        is_question=bool(sem["is_question"]),
        confidence=float(sem["confidence"]),
        clarifications=list(sem["clarifications"]),
        amounts=amounts,
        object_hint=str(sem["object"]),
        product_hint=product,
        geo_hint=geo_hint,
        region_hint=region_hint,
        topic_terms=topic_terms,
    )
