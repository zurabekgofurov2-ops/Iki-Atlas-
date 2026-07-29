"""Интейк-Алгоритм 3 — сведение результатов Алгоритмов 1 и 2.

Объединяет разобранный запрос и аудит данных в единую постановку задачи
(``IntakeTask``) для чёткого понимания: чего хочет пользователь, какие данные
имеются и каких данных не хватает. Дальше эта постановка идёт в поисковый
контур (Алгоритмы 4–6).
"""

from __future__ import annotations

from .models import GapReport, IntakeTask, ParsedQuery

_INTENT_RU = {
    "raise": "повысить",
    "lower": "снизить",
    "launch": "запустить",
    "close": "закрыть/свернуть",
    "expand": "расширить",
    "reduce_costs": "оптимизировать расходы на",
    "hire": "расширить штат",
    "fire": "сократить штат",
    "invest": "инвестировать в",
    "borrow": "привлечь финансирование под",
    "marketing": "продвигать",
    "partner": "выстроить партнёрство по",
    "export": "экспортировать",
    "import": "импортировать",
    "switch": "сменить",
    "assess": "оценить последствия решения",
}

_OBJECT_RU = {
    "rate": "ставку/тариф",
    "price": "цену",
    "salary": "оплату труда",
    "staff": "персонал",
    "budget": "бюджет/издержки",
    "volume": "объём производства/поставок",
    "branch": "сеть точек/филиалов",
    "product": "продукт",
    "marketing_obj": "маркетинг",
    "supplier": "поставщика",
    "quality": "качество/сервис",
    "market": "присутствие на рынке",
}


def merge_task(query: ParsedQuery, gaps: GapReport, geo: str,
               product_ref: str = "") -> IntakeTask:
    """Алгоритм 3: разбор + аудит → единая постановка задачи."""
    intent_ru = _INTENT_RU.get(query.intent, "оценить")
    object_ru = _OBJECT_RU.get(query.object_hint, "")

    action = intent_ru
    if object_ru:
        action += f" {object_ru}"
    if query.magnitude_pct:
        suffix = (" (целевой уровень)"
                  if query.magnitude_kind == "target_level" else "")
        action += f" на {query.magnitude_pct:.0%}{suffix}"

    if query.negated:
        goal = (f"Пользователь рассматривает отказ от действия «{action}» — "
                f"моделируется сохранение текущих условий и альтернативы")
    elif query.is_question:
        goal = f"Пользователь спрашивает, стоит ли {action}"
    else:
        goal = f"Пользователь хочет {action}"
    goal += f"; страна анализа — {geo}."
    if query.geo_hint and query.geo_hint != geo.upper():
        goal += (f" В тексте упомянута другая страна ({query.geo_hint}) — "
                 f"приоритет у выбранной пользователем.")

    product = product_ref or query.product_hint or "goods_normal"

    machine_goal = dict(query.machine_query)
    machine_goal["product_ref"] = product
    machine_goal["geo"] = geo.upper()

    task = IntakeTask(
        goal=goal,
        machine_goal=machine_goal,
        geo=geo.upper(),
        product_ref=product,
        have=dict(gaps.present),
        need=list(gaps.missing_external),
        missing_user=list(gaps.missing_user),
        notes=list(gaps.notes),
    )
    if not gaps.population_ready:
        task.notes.append(
            "Популяция агентов для географии ещё не сгенерирована — "
            "демография внешнего контура обязательна (вход Алгоритма 0 ядра)."
        )
    if query.is_question:
        task.notes.append("Запрос в вопросной форме — итог будет "
                          "рекомендацией «стоит/не стоит».")
    if query.negated:
        task.notes.append("В запросе отрицание действия — моделируются "
                          "текущее положение и альтернативы.")
    task.notes.extend(query.clarifications)
    return task
