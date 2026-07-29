"""Интерфейс Analyst — ровно шесть точек соприкосновения Claude с системой.

ТЗ раздел 5 фиксирует закрытый список из шести функций. Ни в одной из них Claude
не вычисляет решение за конкретного агента — это всегда детерминированный движок
(ТЗ 1.1, 6). Здесь задан контракт; реализации:

* ``OfflineAnalyst`` — детерминированная офлайн-реализация (по умолчанию, без
  ключа и токенов);
* ``AnthropicAnalyst`` — реальные вызовы Claude через Anthropic API (при наличии
  ``ANTHROPIC_API_KEY`` и пакета ``anthropic``).

Функции 4 и 5 не запускаются на бесплатном тарифе (ТЗ 7.2) — оркестрацию этого
делает пайплайн, не сам Analyst.
"""

from __future__ import annotations

import abc
from typing import Any, Dict, List

from ..models import Aggregate, Hypothesis, Scenario


class Analyst(abc.ABC):
    """Контракт шести функций Claude (ТЗ 5)."""

    #: человекочитаемое имя реализации (для отчёта/визуализации)
    name: str = "analyst"

    # -- Функция 1: сбор недостающих вводных (внешний контур, ТЗ 3.2) ------
    @abc.abstractmethod
    def collect_external_contour(
        self, geo: str, decision_text: str, user_inputs: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Найти недостающие данные: законы, госпрограммы, ЦБ, новости, прогнозы."""

    # -- Функция 2: контроль соблюдения рамок реализма (ТЗ 5) --------------
    @abc.abstractmethod
    def realism_control(
        self, marginals: Dict[str, Any], sample_size: int, geo: str
    ) -> Dict[str, Any]:
        """Подтвердить реализм распределения или дать замечание (не считать за агентов)."""

    # -- Функция 3: постановка вопроса для чёрного ящика №1 ----------------
    @abc.abstractmethod
    def frame_question(
        self, decision_text: str, product_ref: str, geo: str,
        external: Dict[str, Any], user_inputs: Dict[str, Any]
    ) -> Scenario:
        """Бизнес-решение пользователя → один тестируемый вопрос (сценарий)."""

    # -- Функция 4: постановка вопроса «а если…?» для чёрного ящика №2 -----
    @abc.abstractmethod
    def frame_what_if(self, base: Scenario, aggregate: Aggregate) -> Scenario:
        """Агрегат по ЧЯ№1 → уточняющее условие «а если…?»."""

    # -- Функция 5: формирование гипотез для чёрного ящика №3 --------------
    @abc.abstractmethod
    def form_hypotheses(
        self, base: Scenario, aggregate: Aggregate
    ) -> List[Hypothesis]:
        """Агрегат по ЧЯ№2 → список гипотез для Алгоритма 3."""

    # -- Функция 6: создание документа с рекомендациями --------------------
    @abc.abstractmethod
    def write_document(
        self, context: Dict[str, Any], aggregates: List[Aggregate],
        hypotheses: List[Hypothesis], verdict: Dict[str, Any],
        external: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Все агрегаты + вводные → текст итогового документа (рекомендация)."""
