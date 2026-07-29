"""Детерминированная офлайн-реализация шести функций Claude.

Работает без ключа и без токенов LLM (ТЗ 7.2 «докуп/баланс» и цель «запуск без
внешних зависимостей»). Реализация **содержательная**, а не «лорем ипсум»: читает
агрегаты, парсит бизнес-решение по правилам и строит осмысленные сценарии,
гипотезы и текст документа. При наличии ключа фабрика подменяет её на
``AnthropicAnalyst`` (реальный Claude).
"""

from __future__ import annotations

from typing import Any, Dict, List

from .. import nlu
from ..engine.products import get_product
from ..geo import get_geography
from ..models import Aggregate, Hypothesis, Scenario
from .base import Analyst


# --------------------------------------------------------------------------
# Парсер бизнес-решения → параметры сценария (используется Функцией 3).
# Направление/величина — общий словарь платформы (iki/nlu.py): «на 10%»,
# «в 2 раза», «вдвое», «на треть», «до 15%», «5–10%», отрицания, вопросы.
# --------------------------------------------------------------------------
_SHARIA = ("шариат", "халяль", "халял", "мурабаха", "иджара", "такафул",
           "мудараба", "исламск")
#: харам-товары: в стране с преобладанием мусульман религиозный фактор
#: для них определяющий (пиво, алкоголь и т.п.)
_HARAM = ("пиво", "пива", "пивн", "алкогол", "вино", "водк", "виски",
          "коньяк", "шампанск", "спиртн")


def parse_decision(decision_text: str, product_ref: str,
                   user_inputs: Dict[str, Any]) -> Scenario:
    """Разобрать текст бизнес-решения в структурированный сценарий."""
    text = (decision_text or "").lower()
    product = get_product(product_ref)

    sem = nlu.analyze(decision_text)
    direction = float(sem["direction"])
    pct = float(sem["magnitude"])
    if sem["magnitude_kind"] == "target_level":
        # целевой уровень без текущего значения — дельту не выдумываем
        pct = 0.0
    dp = direction * pct

    features: Dict[str, float] = {}
    if "без рассроч" in text or "убрать рассроч" in text or "отмен" in text and "рассроч" in text:
        features["no_installment"] = 1.0
    elif "рассроч" in text:
        features["installment"] = 1.0
    if "залог" in text:
        features["collateral_required"] = 1.0
    if "льготн" in text or "грейс" in text or "grace" in text:
        features["grace_period"] = 1.0
    if "цифров" in text or "онлайн" in text or "digital" in text:
        features["digital_onboarding"] = 1.0
    # было: ("долг" and "срок") or "длинн" — из-за приоритета операторов
    # одинокое "длинн" (напр. "длинная очередь клиентов") включало long_term
    # без всякой связи со сроком сделки. "срок" теперь обязателен в обеих ветках.
    if ("долг" in text or "длинн" in text) and "срок" in text:
        features["long_term"] = 1.0
    if "промо" in text or "акци" in text:
        features["promo"] = 1.0

    sharia_alt = any(k in text for k in _SHARIA)
    # процентные продукты финсектора несут потенциальную рибу
    riba = product.family in ("credit", "insurance", "deposit")
    # харам-товары (алкоголь): религиозный штраф движка для товаров
    haram = product.family == "general" and any(k in text for k in _HARAM)

    # Опорная цена/платёж — из пользовательских данных, иначе разумные значения.
    # Абсолютная сумма нужна только там, где важна бюджетная доля покупки (m_share):
    # крупная финансируемая покупка (ипотека) и товары. Для изменения ставки/премии
    # (потребкредит, микрозаём, страхование, депозит) опорной суммы нет — реакция
    # идёт через эластичность и доходный модификатор, а не через долю бюджета.
    income = float(user_inputs.get("income", 6_000_000) or 6_000_000)
    price = float(user_inputs.get("price", user_inputs.get("average_check", 0.0)) or 0.0)
    payment = float(user_inputs.get("payment", 0.0) or 0.0)
    if price <= 0.0:
        if product_ref == "mortgage":
            price = 8.0 * income          # крупная финансируемая покупка жилья
        elif product.family == "general":
            price = 0.15 * income         # средний чек товара
        else:
            price = 0.0                   # изменение ставки/премии — без m_share

    return Scenario(
        product=product.family, product_ref=product_ref,
        description=decision_text.strip(),
        price_change=round(dp, 4), price=price, payment=payment,
        riba=riba, sharia_alt=sharia_alt, haram=haram, features=features,
    )


class OfflineAnalyst(Analyst):
    """Детерминированная офлайн-реализация Analyst (реализует интерфейс base.Analyst)."""

    name = "offline"

    # ------------------------------------------------------------------
    # Функция 1 — сбор внешнего контура (ТЗ 3.2)
    # ------------------------------------------------------------------
    def collect_external_contour(
        self, geo: str, decision_text: str, user_inputs: Dict[str, Any]
    ) -> Dict[str, Any]:
        g = get_geography(geo)
        # Офлайн-контур — структурированные заглушки по 6 категориям ТЗ 3.2.
        # Реальный веб-поиск выполняет API-версия (AnthropicAnalyst); здесь данные
        # помечены source="offline-stub" и датированы источником спецификации.
        contour = {
            "source": "offline-stub",
            "geo": g.code,
            "categories": {
                "legislation": [
                    "Регулирование полноценного исламского банкинга действует "
                    "с 29.06.2026 (актуально для халяль-продуктов, engine-spec 2.7).",
                ],
                "gov_programs": [
                    "Действующие программы льготного кредитования МСБ и ипотеки "
                    "(проверить актуальные условия перед приёмкой).",
                ],
                "central_bank": {
                    "note": "Ключевая ставка, инфляция, курс — требуют подстановки "
                            "актуальных значений ЦБ перед институциональной приёмкой.",
                },
                "international": [
                    "Внешняя торговая/логистическая конъюнктура — заглушка.",
                ],
                "analytics": [
                    "≈44% мусульман глобально предпочитают шариатские продукты; "
                    "в Узбекистане — выше среднего (engine-spec 2.7, 9).",
                ],
                "demography": {
                    "muslim_share": g.muslim_share,
                    "note": "Демографические распределения взяты из seed-конфигурации "
                            "географии; верификация — ответственность Iki (ТЗ 4.3).",
                },
            },
            "gaps_flagged": self._detect_gaps(user_inputs),
        }
        return contour

    @staticmethod
    def _detect_gaps(user_inputs: Dict[str, Any]) -> List[str]:
        needed = ["income", "turnover", "margin", "average_check"]
        present = {k for k, v in user_inputs.items() if v not in (None, "", 0)}
        return [k for k in needed if k not in present]

    # ------------------------------------------------------------------
    # Функция 2 — контроль реализма (ТЗ 5). Настоящая детерминированная проверка.
    # ------------------------------------------------------------------
    def realism_control(
        self, marginals: Dict[str, Any], sample_size: int, geo: str
    ) -> Dict[str, Any]:
        g = get_geography(geo)
        notes: List[str] = []
        approved = True

        # 1) доля мусульман в допуске ±5 п.п. от целевой
        rel = marginals.get("religion_share", {})
        mus = rel.get("muslim", 0.0)
        if abs(mus - g.muslim_share) > 0.05:
            approved = False
            notes.append(
                f"Доля мусульман {mus:.2f} отклоняется от целевой "
                f"{g.muslim_share:.2f} более чем на 5 п.п."
            )

        # 2) региональные доли в допуске
        region_share = marginals.get("region_share", {})
        for r, (w, _) in g.regions.items():
            got = region_share.get(r, 0.0)
            if abs(got - w) > 0.03:
                notes.append(f"Доля региона {r}: {got:.3f} против цели {w:.3f}.")

        # 3) правдоподобие среднего дохода
        avg_income = marginals.get("avg_income", 0)
        med = g.country_median_income()
        if avg_income <= 0 or not (0.5 * med <= avg_income <= 2.0 * med):
            approved = False
            notes.append(
                f"Средний доход {avg_income} вне правдоподобного диапазона "
                f"[{0.5*med:.0f}; {2.0*med:.0f}]."
            )

        # 4) достаточность выборки для промышленного использования
        realism_floor = sample_size >= 30_000
        if not realism_floor:
            notes.append(
                f"Выборка {sample_size} мала для устойчивых агрегатов "
                f"(рекомендуется ≥30 000; floor промышленного масштаба — 500 000)."
            )

        return {
            "function": "F2-realism-control",
            "approved": approved,
            "notes": notes or ["Распределение прошло контроль реализма."],
        }

    # ------------------------------------------------------------------
    # Функция 3 — постановка вопроса для чёрного ящика №1
    # ------------------------------------------------------------------
    def frame_question(
        self, decision_text: str, product_ref: str, geo: str,
        external: Dict[str, Any], user_inputs: Dict[str, Any]
    ) -> Scenario:
        return parse_decision(decision_text, product_ref, user_inputs)

    # ------------------------------------------------------------------
    # Функция 4 — «а если…?» для чёрного ящика №2
    # ------------------------------------------------------------------
    def frame_what_if(self, base: Scenario, aggregate: Aggregate) -> Scenario:
        # смягчение по доминирующему ключевому фактору агрегата
        factor = _top_factor(aggregate)
        scen = _copy_scenario(base)
        scen.description = "а если смягчить условия?"

        if "шариат" in factor or "риба" in factor:
            scen.sharia_alt = True
            scen.description = "а если предложить шариатскую структуру (мурабаха/такафул)?"
        elif "рассроч" in factor or "рост цены" in factor:
            scen.features.pop("no_installment", None)
            scen.features["installment"] = 1.0
            scen.description = "а если добавить рассрочку?"
        elif "долгов" in factor or "доступн" in factor:
            scen.features["grace_period"] = 1.0
            scen.features["long_term"] = 1.0
            scen.description = "а если добавить льготный период и удлинить срок?"
        elif "риск" in factor:
            scen.features["digital_onboarding"] = 1.0
            scen.description = "а если упростить оформление и снизить порог входа?"
        else:
            # общая уступка по цене: вдвое смягчить изменение
            scen.price_change = round(base.price_change * 0.5, 4)
            scen.description = "а если вдвое смягчить изменение цены?"
        return scen

    # ------------------------------------------------------------------
    # Функция 5 — формирование гипотез для чёрного ящика №3
    # ------------------------------------------------------------------
    def form_hypotheses(
        self, base: Scenario, aggregate: Aggregate
    ) -> List[Hypothesis]:
        hyps: List[Hypothesis] = []

        # гипотеза 0: для харам-товара — параллельная халяль-линейка
        if base.haram:
            s = _copy_scenario(base)
            s.haram = False
            s.description = "халяль-альтернатива (безалкогольная линейка)"
            hyps.append(Hypothesis(
                statement="Параллельная безалкогольная (халяль) линейка "
                          "открывает религиозный сегмент рынка.",
                scenario=s,
                rationale="Штраф соответствия снимается — покупка перестаёт "
                          "противоречить нормам для практикующих.",
            ))

        # гипотеза 1: шариатская структура поднимает мусульманский сегмент
        if base.riba and not base.sharia_alt:
            s = _copy_scenario(base)
            s.sharia_alt = True
            hyps.append(Hypothesis(
                statement="Шариатская структура поднимает принятие в мусульманском "
                          "сегменте (снятие штрафа за рибу).",
                scenario=s,
                rationale="engine-spec 2.7/5.3: соответствие шариату переключает "
                          "целый сегмент рынка.",
            ))

        # гипотеза 2: рассрочка сильнее ставки (для кредитных продуктов)
        if base.product == "credit":
            s = _copy_scenario(base)
            s.features.pop("no_installment", None)
            s.features["installment"] = 1.0
            hyps.append(Hypothesis(
                statement="Добавление рассрочки повышает принятие сильнее, чем "
                          "сопоставимое снижение ставки.",
                scenario=s,
                rationale="engine-spec 3.2: спрос на кредит на порядок "
                          "чувствительнее к сроку/рассрочке, чем к ставке.",
            ))

        # гипотеза 3: сегменты с низким yes_rate — цель для смягчения
        weak = _weak_segments(aggregate, limit=1)
        for seg in weak:
            s = _copy_scenario(base)
            s.features["grace_period"] = 1.0
            hyps.append(Hypothesis(
                statement=f"Льготный период поднимает принятие в сегменте "
                          f"«{seg.name}» (yes_rate={seg.yes_rate:.2f}).",
                scenario=s,
                rationale="Целевое смягчение для наиболее чувствительного сегмента.",
            ))

        if not hyps:
            s = _copy_scenario(base)
            s.price_change = round(base.price_change * 0.5, 4)
            hyps.append(Hypothesis(
                statement="Половинное изменение цены заметно повышает принятие.",
                scenario=s,
                rationale="Проверка чувствительности к масштабу ценового сдвига.",
            ))
        return hyps

    # ------------------------------------------------------------------
    # Функция 6 — создание документа с рекомендациями
    # ------------------------------------------------------------------
    def write_document(
        self, context: Dict[str, Any], aggregates: List[Aggregate],
        hypotheses: List[Hypothesis], verdict: Dict[str, Any],
        external: Dict[str, Any]
    ) -> Dict[str, Any]:
        base_agg = aggregates[0]
        final_agg = aggregates[-1]
        yes0 = base_agg.yes_rate
        decision_text = context.get("decision_text", "")

        # направление рекомендации
        if yes0 >= 0.55:
            verdict_word = "принять решение"
            stance = (
                f"Базовый сценарий принимается большинством выборки "
                f"(доля «да» {yes0:.0%}). Рыночная реакция скорее благоприятна."
            )
        elif yes0 <= 0.45:
            verdict_word = "не принимать решение в текущем виде"
            stance = (
                f"Базовый сценарий отвергается большинством выборки "
                f"(доля «да» {yes0:.0%}). Реакция рынка скорее негативна."
            )
        else:
            verdict_word = "принять решение с осторожностью"
            stance = (
                f"Рынок разделён (доля «да» {yes0:.0%}). Итог чувствителен к "
                f"условиям сделки."
            )

        # смягчение, если проверенная гипотеза поднимает принятие
        best = _best_hypothesis(hypotheses)
        mitigation = ""
        if best and best.effect and best.effect > 0.03:
            mitigation = (
                f"Рекомендуемое смягчение: {best.statement} "
                f"(прирост принятия +{best.effect:.0%} по результату проверки)."
            )

        dom = _top_factor(base_agg)
        recommendation = f"Рекомендация: {verdict_word}. {stance}"
        if mitigation:
            recommendation += " " + mitigation

        summary = (
            f"Решение: «{decision_text}». Ключевой фактор реакции — {dom}. "
            f"Доля «да» по базовому сценарию {yes0:.0%}, после уточнения "
            f"{final_agg.yes_rate:.0%}. Классификация отклонения: "
            f"{verdict.get('deviation_class', 'n/a')}."
        )

        return {
            "function": "F6-document",
            "recommendation": recommendation,
            "summary": summary,
            "verdict_word": verdict_word,
            "dominant_factor": dom,
        }


# --------------------------------------------------------------------------
# Вспомогательные функции
# --------------------------------------------------------------------------
def _copy_scenario(s: Scenario) -> Scenario:
    return Scenario(
        product=s.product, product_ref=s.product_ref, description=s.description,
        price_change=s.price_change, price=s.price, payment=s.payment,
        substitutes=s.substitutes, riba=s.riba, sharia_alt=s.sharia_alt,
        haram=s.haram, features=dict(s.features),
    )


def _top_factor(agg: Aggregate) -> str:
    if not agg.dominant_factors:
        return "нет доминирующего фактора"
    return max(agg.dominant_factors.items(), key=lambda kv: kv[1])[0]


def _weak_segments(agg: Aggregate, limit: int = 2):
    all_segs = [s for stats in agg.segments.values() for s in stats]
    all_segs.sort(key=lambda s: s.yes_rate)
    return all_segs[:limit]


def _best_hypothesis(hyps: List[Hypothesis]):
    tested = [h for h in hyps if h.effect is not None]
    if not tested:
        return None
    return max(tested, key=lambda h: h.effect or 0.0)
