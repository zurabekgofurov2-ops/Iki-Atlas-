"""Реализация шести функций Claude через Anthropic API.

Активируется фабрикой при наличии ``ANTHROPIC_API_KEY`` и установленного пакета
``anthropic`` (extra ``anthropic``). Тонкая обёртка: детерминированные части
(движок, алгоритмы, контроль реализма как «истина») остаются за кодом, а Claude
формулирует вопросы/гипотезы и пишет текст документа (ТЗ 5).

Замечание по ТЗ 10.1: для обслуживания внешних платящих клиентов нужен
Commercial API (вопрос условий использования). OAuth-подписки Pro/Max — только
для разработки/тестирования. Реализация читает ключ из окружения и не привязана
к конкретному типу доступа.

Любая ошибка вызова деградирует до офлайн-реализации того же метода — платформа
никогда не падает из-за недоступности LLM.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List

from ..config import DEFAULT_CLAUDE_MODEL
from ..models import Aggregate, Hypothesis, Scenario
from .base import Analyst
from .offline import OfflineAnalyst, parse_decision


class AnthropicAnalyst(Analyst):
    """Реальные вызовы Claude с детерминированным офлайн-фолбэком."""

    name = "anthropic"

    def __init__(self, model: str = DEFAULT_CLAUDE_MODEL):
        import anthropic  # локальный импорт: extra может быть не установлен

        self.model = os.environ.get("IKI_CLAUDE_MODEL", model)
        self._client = anthropic.Anthropic()  # ключ из ANTHROPIC_API_KEY
        self._offline = OfflineAnalyst()

    # -- низкоуровневый вызов --------------------------------------------
    def _ask(self, system: str, user: str, max_tokens: int = 1024) -> str:
        msg = self._client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        parts = [b.text for b in msg.content if getattr(b, "type", "") == "text"]
        return "\n".join(parts).strip()

    @staticmethod
    def _extract_json(text: str) -> Dict[str, Any]:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise ValueError("no JSON object in model response")

    # -- Функция 1 --------------------------------------------------------
    def collect_external_contour(self, geo, decision_text, user_inputs):
        try:
            sys = (
                "Ты — Функция 1 платформы Iki: собираешь недостающий внешний "
                "информационный контур (законы, госпрограммы, данные ЦБ, "
                "международную среду, аналитику, демографию). Верни строгий JSON "
                "с ключами categories и gaps_flagged. Не выдумывай точные числа — "
                "помечай их как требующие верификации."
            )
            usr = (
                f"Страна: {geo}. Бизнес-решение: {decision_text}. "
                f"Имеющиеся данные пользователя: {json.dumps(user_inputs, ensure_ascii=False)}."
            )
            data = self._extract_json(self._ask(sys, usr, 1500))
            data.setdefault("source", "anthropic")
            data.setdefault("geo", geo)
            return data
        except Exception:
            return self._offline.collect_external_contour(geo, decision_text, user_inputs)

    # -- Функция 2 (контроль; истина остаётся детерминированной) ----------
    def realism_control(self, marginals, sample_size, geo):
        # Детерминированная проверка — «источник истины», как надзор Claude (ТЗ 5).
        return self._offline.realism_control(marginals, sample_size, geo)

    # -- Функция 3 --------------------------------------------------------
    def frame_question(self, decision_text, product_ref, geo, external, user_inputs):
        try:
            sys = (
                "Ты — Функция 3 платформы Iki: превращаешь бизнес-решение в ОДИН "
                "тестируемый сценарий для детерминированного движка. Верни JSON с "
                "ключами: price_change (доля, напр. 0.10), features (объект "
                "флагов: no_installment/installment/collateral_required/"
                "grace_period/digital_onboarding/long_term), sharia_alt (bool)."
            )
            usr = f"Продукт: {product_ref}. Решение: {decision_text}."
            data = self._extract_json(self._ask(sys, usr, 600))
            base = parse_decision(decision_text, product_ref, user_inputs)
            base.price_change = round(float(data.get("price_change", base.price_change)), 4)
            if isinstance(data.get("features"), dict):
                base.features.update({k: 1.0 for k, v in data["features"].items() if v})
            base.sharia_alt = bool(data.get("sharia_alt", base.sharia_alt))
            return base
        except Exception:
            return self._offline.frame_question(
                decision_text, product_ref, geo, external, user_inputs
            )

    # -- Функция 4 --------------------------------------------------------
    def frame_what_if(self, base: Scenario, aggregate: Aggregate) -> Scenario:
        # Структуру сценария надёжнее строить детерминированно; Claude-надзор
        # можно добавить как замечание, не меняя контракт.
        return self._offline.frame_what_if(base, aggregate)

    # -- Функция 5 --------------------------------------------------------
    def form_hypotheses(self, base: Scenario, aggregate: Aggregate) -> List[Hypothesis]:
        return self._offline.form_hypotheses(base, aggregate)

    # -- Функция 6 --------------------------------------------------------
    def write_document(self, context, aggregates, hypotheses, verdict, external):
        base = self._offline.write_document(
            context, aggregates, hypotheses, verdict, external
        )
        try:
            sys = (
                "Ты — Функция 6 платформы Iki: пишешь связную рекомендацию для "
                "бизнеса на русском по результатам детерминированной симуляции. "
                "Не выдумывай числа — используй переданные агрегаты. Верни JSON с "
                "ключами recommendation и summary."
            )
            usr = json.dumps({
                "decision": context.get("decision_text"),
                "base_yes_rate": aggregates[0].yes_rate,
                "final_yes_rate": aggregates[-1].yes_rate,
                "dominant_factor": base.get("dominant_factor"),
                "deviation_class": verdict.get("deviation_class"),
            }, ensure_ascii=False)
            data = self._extract_json(self._ask(sys, usr, 1200))
            base["recommendation"] = data.get("recommendation", base["recommendation"])
            base["summary"] = data.get("summary", base["summary"])
        except Exception:
            pass
        return base
