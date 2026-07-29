"""Интейк-Алгоритм 5 — проверка достоверности найденной информации.

ТЗ 11: достоверность автоматически найденных данных требует верификации
источников и датирования. Три детерминированные проверки на каждый факт:

1. **Официальность источника** — источник обязан входить в белый список
   (sources.py) для страны и категории;
2. **Датирование и свежесть** — публикация датирована и не старше допуска
   категории (данные ЦБ устаревают быстрее, чем демография);
3. **Правдоподобие значения** — числа в физически осмысленных границах,
   тексты содержательны (не пустышки).

Непрошедшие факты отбраковываются, их источники попадают в бан-список: по
нему Алгоритм 4 повторяет поиск «уже из других источников, сохраняя те,
которые прошли проверку».
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

from .models import SourcedFact, VerificationReport
from .sources import is_official

#: допустимая давность публикации по категориям, дней
FRESHNESS_DAYS: Dict[str, int] = {
    "central_bank": 120,
    "legislation": 400,
    "gov_programs": 400,
    "international": 45,   # новости протухают быстро
    "analytics": 400,
    "demography": 1200,    # переписи/обследования живут годами
}

#: границы правдоподобия числовых показателей (по хвосту ключа)
VALUE_BOUNDS: Dict[str, Tuple[float, float]] = {
    "inflation_rate": (0.0, 200.0),
    "policy_rate": (0.0, 100.0),
    "fx_rate_usd": (1e-4, 1e6),
    "money_supply": (-50.0, 200.0),
    "gdp_growth_forecast": (-30.0, 30.0),
}

_MIN_TEXT_LEN = 20  # короче — не информация, а отписка


def _parse_date(s: str) -> Optional[date]:
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _check_fact(fact: SourcedFact, geo: str, today: date) -> List[str]:
    """Вернуть список причин отбраковки (пусто — факт достоверен)."""
    reasons: List[str] = []

    # 1) официальность источника
    if not is_official(fact.source, geo, fact.category):
        reasons.append(f"источник «{fact.source}» не входит в белый список "
                       f"официальных для {geo}/{fact.category}")

    # 2) датирование и свежесть
    published = _parse_date(fact.published)
    if published is None:
        reasons.append("публикация не датирована")
    else:
        age = (today - published).days
        limit = FRESHNESS_DAYS.get(fact.category, 365)
        if age < 0:
            reasons.append(f"дата публикации в будущем ({fact.published})")
        elif age > limit:
            reasons.append(f"данные устарели: {age} дн. при допуске {limit} дн. "
                           f"для категории {fact.category}")

    # 3) правдоподобие значения
    if isinstance(fact.value, (int, float)):
        field = fact.key.split(".", 1)[1]
        lo, hi = VALUE_BOUNDS.get(field, (float("-inf"), float("inf")))
        if not (lo <= float(fact.value) <= hi):
            reasons.append(f"значение {fact.value} вне правдоподобных границ "
                           f"[{lo}; {hi}]")
    else:
        text = str(fact.value or "").strip()
        if len(text) < _MIN_TEXT_LEN:
            reasons.append("текстовое значение неинформативно (слишком коротко)")

    return reasons


def verify_facts(facts: List[SourcedFact], geo: str,
                 today: Optional[date] = None) -> VerificationReport:
    """Алгоритм 5: разделить факты на достоверные и отбракованные."""
    today = today or date.today()
    report = VerificationReport()
    banned = set()

    for fact in facts:
        reasons = _check_fact(fact, geo, today)
        if reasons:
            fact.verified = False
            fact.notes.extend(reasons)
            report.rejected.append(fact)
            banned.add(fact.source)
        else:
            fact.verified = True
            report.verified.append(fact)

    report.banned_sources = sorted(banned)
    if report.rejected:
        report.notes.append(
            f"Отбраковано фактов: {len(report.rejected)}; источники под баном "
            f"для повторного поиска: {', '.join(report.banned_sources)}."
        )
    if report.verified:
        report.notes.append(f"Прошли проверку: {len(report.verified)} фактов "
                            f"(источники сохраняются).")
    return report
