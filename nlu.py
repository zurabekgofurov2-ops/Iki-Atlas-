"""Общий детерминированный словарь разбора бизнес-запросов (NLU без LLM).

Единая точка знаний о том, как из свободного текста извлекаются намерение,
объект действия, направление и величина изменения. Используется интейк-
Алгоритмом 1 (``intake/a1_parse.py``) и постановщиком сценария ядра
(``analyst/offline.py::parse_decision``) — чтобы обе точки понимали запросы
одинаково.

Гарантия тотальности: функции этого модуля не бросают исключений и на ЛЮБОЙ
вход (пустой, иноязычный, бессмысленный) возвращают корректную структуру —
в худшем случае намерение «assess» с нулевой уверенностью и списком
уточняющих вопросов.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

# --------------------------------------------------------------------------
# Намерения: (ключ, префиксы слов). Порядок = приоритет при конфликте.
# Русский, распространённые английские бизнес-глаголы и узбекская латиница.
# --------------------------------------------------------------------------
INTENTS: List[Tuple[str, Tuple[str, ...]]] = [
    ("raise", ("подня", "повыс", "повыш", "увелич", "поднима", "удорож",
               "прибав", "нарасти", "наращив", "удво", "утро", "raise",
               "increase", "hike", "boost", "oshir", "ko'tar", "kotar")),
    ("lower", ("сниз", "сниж", "умень", "пониз", "пониж", "скидк", "скидо",
               "удешев", "дешев", "срез", "сброс", "cut", "reduce", "lower",
               "discount", "kamaytir", "tushir", "pasaytir")),
    ("launch", ("запуст", "запуск", "вывест", "вывод", "внедр", "предлож",
                "добав", "откры", "открыв", "создад", "создат", "начн",
                "начат", "старт", "launch", "introduce", "start",
                "ochish", "boshla")),
    ("close", ("закры", "закрыв", "сверн", "свёрт", "прекрат", "прекращ",
               "убрат", "убира", "отмен", "останов", "ликвидир", "распрода",
               "close", "shut", "discontinue", "stop", "yop")),
    ("expand", ("расшир", "экспанс", "масштаб", "выйт", "выход", "охват",
                "expand", "scale", "enter", "kengay")),
    ("reduce_costs", ("оптимизир", "эконом", "сокращ", "урез", "срезат",
                      "optimize", "streamline", "tejash")),
    ("hire", ("найм", "нанят", "нанима", "набор", "набрат", "hire",
              "recruit", "yollash")),
    ("fire", ("увольн", "сократит", "распуст", "layoff", "dismiss")),
    ("invest", ("инвестир", "вложи", "вложен", "модерниз", "автоматиз",
                "цифровиз", "оборудован", "invest", "modernize", "upgrade",
                "digitalize", "sarmoya")),
    ("borrow", ("привлеч", "занят", "облигаци", "рефинансир", "borrow",
                "refinance", "qarz")),
    ("marketing", ("реклам", "промо", "акци", "маркетинг", "продвиж",
                   "продвига", "brand", "advertis", "promote", "reklama")),
    ("partner", ("партнёр", "партнер", "сотруднич", "франшиз", "франчайз",
                 "слияни", "поглощ", "коопер", "partner", "franchise",
                 "merge", "hamkor")),
    ("export", ("экспорт", "вывоз", "export", "eksport")),
    ("import", ("импорт", "ввоз", "import")),
    ("switch", ("смен", "смени", "перейт", "переход", "замен", "switch",
                "migrate", "almashtir")),
    ("assess", ("оцен", "оцени", "стоит", "прогноз", "проанализ", "анализ",
                "посчит", "рассчит", "смодел", "провер", "сравн", "выгодн",
                "целесообраз", "риск", "перспектив", "assess", "evaluate",
                "forecast", "compare", "baholash")),
]

_INTENT_KEYS = {k for k, _ in INTENTS}

#: намерения, для которых «направление» изменения имеет знак
_DIRECTIONAL = {"raise": 1.0, "lower": -1.0}

# --------------------------------------------------------------------------
# Объекты действия
# --------------------------------------------------------------------------
OBJECTS: List[Tuple[str, Tuple[str, ...]]] = [
    ("rate", ("ставк", "ставо", "процент", "тариф", "преми", "комисси",
              "маржинальност", "rate", "stavka", "foiz")),
    ("price", ("цен", "стоимост", "прайс", "чек", "price", "narx")),
    ("salary", ("зарплат", "оклад", "жалован", "salary", "wage", "maosh",
                "oylik")),
    ("staff", ("штат", "сотрудник", "персонал", "работник", "кадр",
               "staff", "employee", "xodim")),
    ("budget", ("бюджет", "расход", "издержк", "затрат", "себестоимост",
                "cost", "budget", "xarajat")),
    ("volume", ("объём", "объем", "производств", "выпуск", "мощност",
                "поставк", "закупк", "volume", "output", "hajm")),
    ("branch", ("филиал", "отделени", "точк", "магазин", "офис", "branch",
                "outlet", "filial")),
    ("product", ("продукт", "кредит", "займ", "заем", "ипотек", "депозит",
                 "вклад", "страхов", "полис", "товар", "услуг", "ассортимент",
                 "линейк", "product", "mahsulot", "xizmat")),
    ("marketing_obj", ("реклам", "маркетинг", "промо", "бренд", "brand",
                       "reklama")),
    ("supplier", ("поставщик", "подрядчик", "сырь", "supplier",
                  "yetkazib")),
    ("quality", ("качеств", "сервис", "обслуживани", "quality", "sifat")),
    ("market", ("рынок", "рынк", "сегмент", "аудитор", "регион", "географ",
                "market", "bozor")),
]

# --------------------------------------------------------------------------
# Величины: словесные множители и доли
# --------------------------------------------------------------------------
#: префикс слова → множитель («поднять вдвое» = ×2)
MULT_WORDS: Dict[str, float] = {
    "вдво": 2.0, "удво": 2.0, "двукрат": 2.0, "вполтора": 1.5,
    "втро": 3.0, "утро": 3.0, "трёхкрат": 3.0, "трехкрат": 3.0,
    "вчетверо": 4.0, "впятеро": 5.0, "вдесятеро": 10.0,
}
#: префикс слова → доля («уменьшить наполовину» = 50%)
FRACTION_WORDS: Dict[str, float] = {
    "наполовину": 0.5, "половин": 0.5,
    "треть": 1.0 / 3.0, "четверт": 0.25, "десятин": 0.1,
    "втрое?": 0.0,  # заглушка, не совпадает (защита от случайных ключей)
}

_PCT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:%|проц\w*|percent|foiz)")
_PCT_RANGE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*[-–—]\s*(\d+(?:[.,]\d+)?)\s*(?:%|проц\w*)")
_TIMES_RE = re.compile(r"в\s+(\d+(?:[.,]\d+)?)\s*раз")
_TARGET_RE = re.compile(r"до\s+(\d+(?:[.,]\d+)?)\s*(?:%|проц\w*)")
_PP_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:п\.?\s?п\.?|процентн\w+\s+пункт\w*)")
#: «с 68% до 45%», «от 68% до уровня 45%» — точная дельта И знак изменения
_FROMTO_RE = re.compile(
    r"(?:с|со|от)\s+(\d+(?:[.,]\d+)?)\s*%\s+до\s+"
    r"(?:уровня\s+|отметки\s+|значения\s+)?(\d+(?:[.,]\d+)?)\s*%")

_WORD_RE = re.compile(r"[а-яёa-z][а-яё'\-a-z]*|\d+(?:[.,]\d+)?%?",
                      re.IGNORECASE)

_NEGATORS = {"не", "без", "нельзя", "против", "not", "no"}
_QUESTION_MARKERS = ("стоит ли", "выгодно ли", "имеет ли смысл", "что будет",
                     "что если", "а если", "как отреагир", "как повлия",
                     "сможем ли", "надо ли", "нужно ли", "should we",
                     "what if", "целесообразно ли")


def tokenize(text: str) -> List[str]:
    """Слова в нижнем регистре, без пунктуации. Никогда не бросает."""
    return [w.lower() for w in _WORD_RE.findall(text or "")]


def _match_prefix(word: str, prefixes: Tuple[str, ...]) -> bool:
    return any(word.startswith(p) for p in prefixes)


def detect_intents(tokens: List[str]) -> Tuple[str, List[str], bool]:
    """(основное намерение, вторичные, есть ли отрицание основного).

    Основное — первое по позиции в тексте с учётом приоритета словаря;
    отрицание — частица непосредственно перед глаголом («не поднимать»).
    """
    found: List[Tuple[int, str, bool]] = []  # (позиция, ключ, отрицание)
    for pos, w in enumerate(tokens):
        for key, prefixes in INTENTS:
            if _match_prefix(w, prefixes):
                neg = pos > 0 and tokens[pos - 1] in _NEGATORS
                if not any(f[1] == key for f in found):
                    found.append((pos, key, neg))
                break
    if not found:
        return "assess", [], False
    found.sort(key=lambda f: f[0])
    primary = found[0]
    # «assess» — обёртка («стоит ли…», «оценить…»): если дальше в тексте есть
    # содержательное действие («стоит ли ПОДНИМАТЬ цену») — приоритет у него
    if primary[1] == "assess":
        for f in found[1:]:
            if f[1] != "assess":
                primary = f
                break
    secondary = [k for _, k, _ in found if k != primary[1]]
    return primary[1], secondary, primary[2]


def detect_object(tokens: List[str]) -> str:
    for key, prefixes in OBJECTS:
        for w in tokens:
            if _match_prefix(w, prefixes):
                return key
    return ""


def extract_magnitude(text: str, tokens: List[str],
                      direction: float) -> Tuple[float, str]:
    """(величина изменения как доля, вид величины).

    Виды: ``relative`` («на 10%»), ``multiplier`` («в 2 раза», «вдвое»),
    ``target_level`` («до 15%» — целевой уровень, дельта неизвестна),
    ``points`` («на 2 п.п.»), ``none``.
    """
    text = (text or "").lower()

    m = _PCT_RANGE_RE.search(text)
    if m:
        lo = float(m.group(1).replace(",", "."))
        hi = float(m.group(2).replace(",", "."))
        return round((lo + hi) / 200.0, 4), "relative"

    m = _TARGET_RE.search(text)
    if m:
        return round(float(m.group(1).replace(",", ".")) / 100.0, 4), \
            "target_level"

    m = _TIMES_RE.search(text)
    if m:
        k = float(m.group(1).replace(",", "."))
        if k > 0:
            # «поднять в k раз» → +(k−1); «снизить в k раз» → −(1−1/k)
            mag = (k - 1.0) if direction >= 0 else (1.0 - 1.0 / k)
            return round(mag, 4), "multiplier"

    for w in tokens:
        for prefix, k in MULT_WORDS.items():
            if w.startswith(prefix):
                mag = (k - 1.0) if direction >= 0 else (1.0 - 1.0 / k)
                return round(mag, 4), "multiplier"
        for prefix, frac in FRACTION_WORDS.items():
            if frac and w.startswith(prefix):
                return round(frac, 4), "relative"

    m = _PP_RE.search(text)
    if m:
        return round(float(m.group(1).replace(",", ".")) / 100.0, 4), "points"

    m = _PCT_RE.search(text)
    if m:
        return round(float(m.group(1).replace(",", ".")) / 100.0, 4), \
            "relative"

    return 0.0, "none"


def is_question(text: str) -> bool:
    low = (text or "").lower()
    return "?" in low or any(q in low for q in _QUESTION_MARKERS)


def analyze(text: str) -> Dict[str, object]:
    """Полный разбор: намерение, объект, направление, величина, флаги.

    Никогда не бросает исключений; на любом входе возвращает валидную
    структуру с ``confidence`` и списком ``clarifications`` — что именно
    не удалось понять и что стоило бы уточнить у пользователя.
    """
    tokens = tokenize(text)
    intent, secondary, negated = detect_intents(tokens)
    obj = detect_object(tokens)
    q = is_question(text)

    direction = _DIRECTIONAL.get(intent, 0.0)
    magnitude, kind = extract_magnitude(text, tokens, direction)
    # «с X% до Y%» — самый надёжный сигнал: задаёт И знак, И точную величину,
    # поэтому переопределяет и намерение-направление, и грубую эвристику ниже
    ft = _FROMTO_RE.search((text or "").lower())
    if ft:
        frm = float(ft.group(1).replace(",", "."))
        to = float(ft.group(2).replace(",", "."))
        if frm > 0:
            rel = (to - frm) / frm
            direction = 1.0 if rel > 0 else (-1.0 if rel < 0 else direction)
            magnitude, kind = round(abs(rel), 4), "relative"
    # явный процент без глагола направления читается как повышение
    elif magnitude and kind in ("relative", "points") and direction == 0.0 \
            and intent in ("assess", "launch"):
        direction = 1.0
    if negated:
        direction = 0.0

    clarifications: List[str] = []
    confidence = 0.0
    if not tokens:
        clarifications.append("Запрос пуст — опишите бизнес-решение.")
    else:
        confidence += 0.4 if intent != "assess" or q else 0.2
        confidence += 0.3 if obj else 0.0
        confidence += 0.3 if kind != "none" else 0.0
        if intent == "assess" and not obj and kind == "none" and not q:
            clarifications.append(
                "Не удалось распознать конкретное действие — уточните, что "
                "именно планируете изменить (цена, ставка, продукт, рынок…).")
        if kind == "target_level":
            clarifications.append(
                "Указан целевой уровень («до …%») — для точной дельты "
                "укажите текущее значение показателя.")
        if negated:
            clarifications.append(
                "В запросе отрицание действия — сценарии строятся вокруг "
                "текущего положения и альтернатив.")
        if _DIRECTIONAL.get(intent) and kind == "none":
            clarifications.append(
                "Направление понятно, но величина не указана — будут "
                "проверены зондирующие сценарии ±5–15%.")

    return {
        "intent": intent,
        "intent_secondary": secondary,
        "object": obj,
        "direction": direction,
        "magnitude": magnitude,
        "magnitude_kind": kind,
        "negated": negated,
        "is_question": q,
        "confidence": round(min(confidence, 1.0), 2),
        "clarifications": clarifications,
    }
