"""Интейк-Алгоритм 8 — принципы разделения характеристик между агентами.

Вход — машинный массив Алгоритма 7 (цифровые и текстовые данные, понятные
программе). Выход — индивидуальный, собранный под запрос пользователя набор
принципов (``DistributionPrinciples``): по каждой характеристике агента —
правило, КАК её значения распределяются по популяции, и на каких данных
это правило основано.

Дальше Алгоритм 8 «даёт указание» Алгоритму 9 создать агентов по этим
принципам (оркестрация — preparation.py). Всё детерминировано, без LLM.
"""

from __future__ import annotations

from ..geo import PROFESSIONS, GeoProfile, get_geography
from .models import (CharacteristicRule, DistributionPrinciples, IntakeTask,
                     MachineInput)


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def build_principles(machine: MachineInput, task: IntakeTask
                     ) -> DistributionPrinciples:
    """Алгоритм 8: машинный массив А7 → принципы разделения характеристик."""
    geo = get_geography(task.geo)

    inflation = machine.numeric.get("central_bank.inflation_rate", 0.09)
    policy = machine.numeric.get("central_bank.policy_rate", 0.13)
    gdp = machine.numeric.get("analytics.gdp_growth_forecast", 0.045)

    # Индексация номинальных доходов: медианы гео заданы на дату спецификации,
    # инфляция из данных ЦБ двигает номинал (полугодовая индексация).
    income_index = round(_clamp(1.0 + 0.5 * inflation, 1.0, 1.25), 4)
    # Дорогие деньги (ставка ЦБ выше нейтральной ~12%) → осторожнее агенты.
    risk_shift = round(_clamp(0.35 * (policy - 0.12), -0.06, 0.06), 4)
    # Оптимизм деловой активности от прогноза роста ВВП.
    business_scale = round(_clamp(1.0 + 1.5 * (gdp - 0.045), 0.8, 1.25), 4)

    cb_refs = [k for k in ("central_bank.inflation_rate",
                           "central_bank.policy_rate") if k in machine.numeric]
    gdp_refs = [k for k in ("analytics.gdp_growth_forecast",)
                if k in machine.numeric]
    demo_refs = [k for k in machine.text if k.startswith("demography.")]

    rules = [
        CharacteristicRule(
            trait="region",
            principle="Агенты распределяются по регионам пропорционально долям "
                      "населения страны; у каждого региона своя медиана дохода.",
            distribution={r: w for r, (w, _) in geo.regions.items()},
            based_on=demo_refs or ["demography.marginals"],
        ),
        CharacteristicRule(
            trait="age",
            principle="Возраст — по полосам национальной возрастной структуры; "
                      "прайм-возраст (30–50) смещён к верхним доходным полосам.",
            distribution=[list(b) for b in geo.age_bands],
            based_on=demo_refs or ["demography.marginals"],
        ),
        CharacteristicRule(
            trait="income",
            principle=f"Доход — медиана региона × доходная полоса × индекс "
                      f"инфляции {income_index} (номинал индексируется по "
                      f"данным ЦБ); независимая генерация от региона/возраста "
                      f"запрещена.",
            distribution={"income_index": income_index},
            based_on=cb_refs or ["central_bank.inflation_rate"],
        ),
        CharacteristicRule(
            trait="profession",
            principle="Профессия — условно по доходной полосе (высокий доход "
                      "тянет к ИТ/финансам); веса — национальная структура "
                      "занятости.",
            distribution={p.key: p.weight for p in PROFESSIONS},
            based_on=demo_refs or ["demography.marginals"],
        ),
        CharacteristicRule(
            trait="religion",
            principle="Доля мусульман — по демографии страны; религиозность "
                      "(observance) — смесь светских/умеренных/строгих внутри "
                      "мусульманского сегмента.",
            distribution={"muslim_share": geo.muslim_share},
            based_on=demo_refs or ["demography.marginals"],
        ),
        CharacteristicRule(
            trait="family",
            principle="Брак и дети — условно по возрасту (вероятность брака "
                      "растёт к 30–45, детность пуассоновская по возрасту и "
                      "браку).",
            distribution={"model": "conditional-age"},
            based_on=demo_refs or ["demography.marginals"],
        ),
        CharacteristicRule(
            trait="entrepreneurship",
            principle=f"Доля предпринимателей — базовая ставка страны × "
                      f"деловой оптимизм {business_scale} (прогноз ВВП); "
                      f"выше в торговле и услугах.",
            distribution={"rate": round(_clamp(
                geo.business_owner_rate * business_scale, 0.02, 0.20), 4)},
            based_on=gdp_refs or ["analytics.forecasts"],
        ),
        CharacteristicRule(
            trait="risk_aversion",
            principle=f"Риск-аверсия — растёт с возрастом и нестабильностью "
                      f"профессии; сдвиг {risk_shift:+} от ставки ЦБ "
                      f"(дорогие деньги → осторожность).",
            distribution={"shift": risk_shift},
            based_on=cb_refs or ["central_bank.policy_rate"],
        ),
    ]

    notes = [
        f"Принципы собраны индивидуально под запрос: «{task.goal}»",
        f"Числовые поправки: индекс доходов {income_index}, сдвиг риска "
        f"{risk_shift:+}, деловой оптимизм {business_scale}.",
    ]
    user_income = machine.numeric.get("user.income")
    if user_income:
        med = geo.country_median_income()
        seg = ("верхнему" if user_income > 1.5 * med
               else "нижнему" if user_income < 0.6 * med else "среднему")
        notes.append(f"Клиент по доходу относится к {seg} сегменту рынка "
                     f"({user_income:,.0f} против медианы {med:,.0f}).")

    return DistributionPrinciples(
        geo=task.geo, rules=rules,
        income_index=income_index, risk_shift=risk_shift,
        business_scale=business_scale, notes=notes,
    )


def to_geo_profile(p: DistributionPrinciples) -> GeoProfile:
    """Принципы → гео-профиль для генератора (Алгоритм 9 передаёт его в
    механику стратифицированной выборки IPF)."""
    geo = get_geography(p.geo)
    ent = p.rule("entrepreneurship")
    rate = (ent.distribution.get("rate", geo.business_owner_rate)
            if ent else geo.business_owner_rate)
    return GeoProfile(
        code=geo.code, name=geo.name, currency=geo.currency,
        regions={r: (w, inc * p.income_index)
                 for r, (w, inc) in geo.regions.items()},
        age_bands=list(geo.age_bands),
        muslim_share=geo.muslim_share,
        business_owner_rate=rate,
    )
