"""Интейк-Алгоритм 2 — аудит данных: вычисляет, каких данных не хватает.

Пользователь обязан ввести только собственную отчётность (ТЗ 3.1, остальное по
желанию). Всё прочее платформа обязана определить и добрать сама (ТЗ 3.2):
законодательство, госпрограммы, данные ЦБ, международную среду (мировые
новости по тематике запроса), прогнозы аналитических центров — в реалиях
страны запроса, — плюс демографическую статистику для запуска агентов
(Алгоритм 0 ядра, ТЗ 4).

Выход — ``GapReport``: что уже есть и какие требования не закрыты.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .models import DataRequirement, GapReport, ParsedQuery

#: Поля отчётности пользователя (ТЗ 3.1). Их НЕ ищем в сети — только у
#: пользователя; отсутствие фиксируется как пробел отчёта (gaps_flagged).
USER_REPORT_FIELDS: Dict[str, str] = {
    "turnover": "оборот",
    "income": "доход",
    "expenses": "расходы",
    "profit": "прибыль",
    "ltv": "LTV",
    "cac": "CAC",
    "average_check": "средний чек",
    "margin": "маржинальность",
    "client_structure": "структура клиентов",
    "debt_load": "долговая нагрузка",
}


def _external_requirements(query: ParsedQuery, geo: str) -> List[DataRequirement]:
    """Требования внешнего контура по шести категориям ТЗ 3.2.

    Тематические термины запроса попадают в search_terms — новости и аналитика
    ищутся «касательно этой или около этой тематики», а не вообще.
    """
    topic = tuple(query.topic_terms)
    return [
        # 1. Законодательство
        DataRequirement(
            key="legislation.relevant_acts", category="legislation",
            description="Действующие законы и нормативные акты по тематике запроса",
            required=True, numeric=False, search_terms=topic),
        DataRequirement(
            key="legislation.tax_changes", category="legislation",
            description="Налоговые изменения, влияющие на решение",
            required=False, numeric=False, search_terms=topic),
        # 2. Государственные программы
        DataRequirement(
            key="gov_programs.active", category="gov_programs",
            description="Действующие и планируемые программы, субсидии, инициативы",
            required=True, numeric=False, search_terms=topic),
        # 3. Данные Центрального банка
        DataRequirement(
            key="central_bank.inflation_rate", category="central_bank",
            description="Текущая инфляция, % годовых",
            required=True, numeric=True, search_terms=("инфляция",)),
        DataRequirement(
            key="central_bank.policy_rate", category="central_bank",
            description="Ключевая (основная) ставка ЦБ, % годовых",
            required=True, numeric=True, search_terms=("ключевая ставка",)),
        DataRequirement(
            key="central_bank.fx_rate_usd", category="central_bank",
            description="Официальный курс национальной валюты к USD",
            required=True, numeric=True, search_terms=("курс валюты",)),
        DataRequirement(
            key="central_bank.money_supply", category="central_bank",
            description="Денежная масса и банковская статистика",
            required=False, numeric=True, search_terms=("денежная масса",)),
        # 4. Международная среда
        DataRequirement(
            key="international.world_news", category="international",
            description="Мировые новости по тематике запроса и смежным темам",
            required=True, numeric=False, search_terms=topic),
        # 5. Аналитические центры
        DataRequirement(
            key="analytics.forecasts", category="analytics",
            description="Прогнозы и исследования аналитических центров",
            required=True, numeric=False, search_terms=topic),
        DataRequirement(
            key="analytics.gdp_growth_forecast", category="analytics",
            description="Прогноз роста ВВП страны, % год к году",
            required=False, numeric=True, search_terms=("прогноз ВВП",)),
        # 6. Демографическая статистика (данные для запуска агентов)
        DataRequirement(
            key="demography.marginals", category="demography",
            description="Возрастные, доходные, региональные, профессиональные "
                        "распределения населения (для популяции агентов)",
            required=True, numeric=False, search_terms=("демография",)),
    ]


def audit_gaps(query: ParsedQuery, user_inputs: Dict[str, Any], geo: str,
               population_ready: Optional[bool] = None) -> GapReport:
    """Алгоритм 2: определить имеющиеся данные и вычислить пробелы."""
    user_inputs = user_inputs or {}
    report = GapReport()

    # -- что уже есть от пользователя (отчётность 3.1 и добровольные данные) --
    for key, value in user_inputs.items():
        if value not in (None, "", 0):
            report.present[f"user.{key}"] = value

    # -- пробелы отчётности: пользователь не обязан, но фиксируем (3.1) -------
    report.missing_user = [
        k for k in USER_REPORT_FIELDS
        if user_inputs.get(k) in (None, "", 0)
    ]

    # -- готова ли популяция агентов для географии ----------------------------
    if population_ready is None:
        try:
            from ..population.library import PopulationLibrary
            population_ready = PopulationLibrary().meta(geo) is not None
        except Exception:
            population_ready = False
    report.population_ready = bool(population_ready)

    # -- требования внешнего контура (3.2), не закрытые пользователем --------
    for req in _external_requirements(query, geo):
        override = user_inputs.get(req.key) or user_inputs.get(
            req.key.split(".", 1)[1])
        if override not in (None, "", 0):
            report.present[req.key] = override
            continue
        if req.category == "demography" and report.population_ready:
            # популяция уже сгенерирована и хранится постоянно (ТЗ 4.3) —
            # демографический пробел закрыт библиотекой
            report.present[req.key] = "population-library"
            continue
        report.missing_external.append(req)

    if report.missing_user:
        report.notes.append(
            "Пробелы отчётности пользователя (не ищутся в сети): "
            + ", ".join(USER_REPORT_FIELDS[k] for k in report.missing_user) + "."
        )
    report.notes.append(
        f"Внешний контур: не хватает {len(report.missing_external)} позиций "
        f"по стране {geo}."
    )
    return report
