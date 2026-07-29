"""Тарифная система (ТЗ, раздел 7).

Пять тарифов из таблицы 7.1: один бесплатный + четыре платных. Различаются
размером выборки агентов (точность прогноза), включённым лимитом отчётов и ценой
докупа сверх лимита.

Расхождение в ТЗ (открытый вопрос для Iki, ср. раздел 12): интро раздела 7 и
заголовок 7.1 говорят «шесть тарифов (1 бесплатный + 5 платных)», тогда как сама
таблица 7.1 и раздел 1.2 описывают пять тарифов (1 бесплатный + 4 платных).
Реализована конкретная таблица 7.1 как авторитетный источник; при появлении
шестого тарифа он добавляется одной записью ниже.

Бесплатный тариф (ТЗ 7.2) — особая логика: бессрочный (не триал), задействует
только Функции 1, 2, 3, 6 (нет цикла «а если» и проверки гипотез), 1 отчёт/мес,
докуп недоступен, требует верификацию аккаунта.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set


@dataclass(frozen=True)
class TierSpec:
    key: str
    label: str
    agents_min: int
    agents_max: int
    default_agents: int
    cost_per_report_usd: str  # справочно (себестоимость — оценка, ТЗ 12)
    price_month_usd: float
    reports_included: int
    topup_standard_usd: Optional[float]  # None = докуп недоступен
    topup_balance_usd: Optional[float]  # цена докупа с предоплаченного баланса (−50%)
    enabled_functions: Set[int]  # какие из 6 функций Claude активны (ТЗ 7.2)
    requires_verification: bool = False
    balance_enabled: bool = True
    audience: str = ""
    # Право на реактивную динамику рынка (Decision Intelligence, Фаза 1):
    # многопериодное равновесие с ответом конкурентов/СМИ/регулятора. На
    # бесплатном/базовом — обычная одношаговая диффузия; на платных выше —
    # реактивная модель. Гейтится вместе с флагом reactive в Pipeline.run.
    reactive_dynamics: bool = False
    # Право на методологию точности (Decision Intelligence, Фаза 2): честный
    # интервал уверенности (ансамбль + бюджет ошибки + режим + конформная
    # поправка). Гейтится вместе с флагом accuracy в Pipeline.run.
    accuracy_intervals: bool = False
    # Право на мониторинг последствий решения (Decision Intelligence, Фаза 4):
    # триггеры пересчёта + офлайн-контур iki monitor. На платных выше базового.
    monitoring: bool = False
    # Накопление исходов в леджер (Фаза 0/3) — у ВСЕХ тарифов, включая
    # бесплатный: чем больше данных, тем точнее общая модель.
    outcome_tracking: bool = True

    @property
    def is_free(self) -> bool:
        return self.price_month_usd == 0.0

    @property
    def topup_available(self) -> bool:
        return self.topup_standard_usd is not None


# Полный набор из шести функций Claude (ТЗ 5).
_ALL_FUNCTIONS: Set[int] = {1, 2, 3, 4, 5, 6}
# Бесплатный тариф: только 1, 2, 3, 6 (ТЗ 7.2).
_FREE_FUNCTIONS: Set[int] = {1, 2, 3, 6}


TIERS: Dict[str, TierSpec] = {
    "free": TierSpec(
        key="free", label="Бесплатный",
        agents_min=30_000, agents_max=50_000, default_agents=40_000,
        cost_per_report_usd="≈$0,2–0,5", price_month_usd=0.0,
        reports_included=1, topup_standard_usd=None, topup_balance_usd=None,
        enabled_functions=set(_FREE_FUNCTIONS), requires_verification=True,
        balance_enabled=False,
        audience="Пробный доступ / разовое личное решение",
    ),
    "basic": TierSpec(
        key="basic", label="Базовый",
        agents_min=100_000, agents_max=100_000, default_agents=100_000,
        cost_per_report_usd="≈$0,3–0,8", price_month_usd=10.0,
        reports_included=5, topup_standard_usd=3.0, topup_balance_usd=1.5,
        enabled_functions=set(_ALL_FUNCTIONS),
        audience="Индивидуальный пользователь / ИП",
    ),
    "premium": TierSpec(
        key="premium", label="Премиум",
        agents_min=200_000, agents_max=300_000, default_agents=250_000,
        cost_per_report_usd="≈$0,8–1,8", price_month_usd=35.0,
        reports_included=7, topup_standard_usd=8.0, topup_balance_usd=4.0,
        enabled_functions=set(_ALL_FUNCTIONS), reactive_dynamics=True,
        accuracy_intervals=True, monitoring=True,
        audience="Малый и средний бизнес",
    ),
    "tactical": TierSpec(
        key="tactical", label="Тактический",
        agents_min=400_000, agents_max=500_000, default_agents=500_000,
        cost_per_report_usd="≈$1–2,5", price_month_usd=450.0,
        reports_included=5, topup_standard_usd=150.0, topup_balance_usd=75.0,
        enabled_functions=set(_ALL_FUNCTIONS), reactive_dynamics=True,
        accuracy_intervals=True, monitoring=True,
        audience="Институциональный, операционный контур (банки, МФО, страховые)",
    ),
    "strategic": TierSpec(
        key="strategic", label="Стратегический",
        agents_min=600_000, agents_max=1_500_000, default_agents=800_000,  # потолок поднят до 1,5 млн (решение заказчика)
        cost_per_report_usd="≈$2,5–5", price_month_usd=1200.0,
        reports_included=6, topup_standard_usd=350.0, topup_balance_usd=175.0,
        enabled_functions=set(_ALL_FUNCTIONS), reactive_dynamics=True,
        accuracy_intervals=True, monitoring=True,
        audience="Институциональный, высокие ставки, максимальная точность",
    ),
}

#: Институциональные тарифы — требуют проверки структуры собственности (ТЗ 10.3).
INSTITUTIONAL_TIERS: Set[str] = {"tactical", "strategic"}


def get_tier(key: str) -> TierSpec:
    t = TIERS.get(key)
    if t is None:
        raise KeyError(
            f"Неизвестный тариф '{key}'. Доступны: {', '.join(TIERS)}."
        )
    return t


def list_tiers() -> List[Dict]:
    out = []
    for t in TIERS.values():
        out.append({
            "key": t.key, "label": t.label,
            "agents": t.default_agents,
            "agents_range": [t.agents_min, t.agents_max],
            "price_month_usd": t.price_month_usd,
            "reports_included": t.reports_included,
            "topup_standard_usd": t.topup_standard_usd,
            "topup_balance_usd": t.topup_balance_usd,
            "enabled_functions": sorted(t.enabled_functions),
            "requires_verification": t.requires_verification,
            "audience": t.audience,
            # возможности Decision Intelligence, разблокируемые тарифом —
            # фронтенд по ним включает/гасит переключатели анализа
            "reactive_dynamics": t.reactive_dynamics,
            "accuracy_intervals": t.accuracy_intervals,
            "monitoring": t.monitoring,
            "outcome_tracking": t.outcome_tracking,
        })
    return out


def functions_for_tier(key: str) -> Set[int]:
    return set(get_tier(key).enabled_functions)


def oneoff_report_price(key: str) -> Optional[float]:
    """Разовый отчёт без подписки — по цене докупа тарифа, без скидки баланса (7.3)."""
    return get_tier(key).topup_standard_usd
