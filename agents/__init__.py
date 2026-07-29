"""Слой гетерогенных агентов Iki — экономика типизированных сущностей, за флагом.

Агент — не только человек, а любая действующая сущность: человек, фирма,
домохозяйство, фонд, организация, техника/оборудование, продукт. Единый интерфейс
над смесью типов; «человек» делегирует в верифицированный движок, прочие несут
first-cut приоры (candidate). Решение политики распространяется через типы
(фирма→занятость→люди→домохозяйства) — субстрат экономико-масштабной симуляции
для стратегического планирования.

За флагом ``IKI_AGENTS`` (по умолчанию выкл): при OFF пакет не импортируется,
человеческий движок и весь поток байт-в-байт прежние.
"""

from __future__ import annotations

from .base import (KINDS, Entity, EntityResponse, respond, register_behavior,
                   BEHAVIORS)
from . import kinds  # регистрирует поведение видов
from .economy import Economy
from .generate import generate_economy

__all__ = ["KINDS", "Entity", "EntityResponse", "respond", "register_behavior",
           "BEHAVIORS", "Economy", "generate_economy"]
