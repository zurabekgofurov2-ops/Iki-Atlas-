"""Интейк-Алгоритм 10 — проверка реалистичности агентов и сценариев.

Две обязанности:

1. **Агенты**: характеристики, которыми Алгоритм 9 наделил агентов, обязаны
   соответствовать принципам Алгоритма 8 (доли регионов, доля мусульман,
   медианный доход, диапазоны возраста и риска) — детерминированная сверка
   маргиналов.

2. **Сценарии**: Алгоритм 10 «просматривает» каждый сценарий Алгоритма 9 и
   «задаёт вопрос» базе данных Алгоритма 4: «существуют ли такие прогнозы
   среди найденной тобой информации?» (``MaterialBase.supports``). Сценарий,
   ссылки которого не находятся в базе, признаётся выдуманным и отклоняется.
   Дополнительно отсекаются сценарии-«чёрные лебеди» (|изменение| > 70%,
   порог Алгоритма 5 ядра, ТЗ 6.3).
"""

from __future__ import annotations

from typing import Dict, List

from .. import config
from ..models import AgentProfile
from .a4_search import MaterialBase
from .models import DistributionPrinciples, RealismReport, ScenarioDraft


def _check_agents(agents: List[AgentProfile],
                  principles: DistributionPrinciples) -> List[str]:
    """Сверка маргиналов созданной популяции с принципами А8.

    Возвращает список замечаний (пусто — агенты реалистичны).
    """
    from .a8_principles import to_geo_profile
    problems: List[str] = []
    if not agents:
        return ["популяция пуста"]
    n = len(agents)
    geo_like = to_geo_profile(principles)

    # доли регионов (допуск 3 п.п.)
    region_counts: Dict[str, int] = {}
    for a in agents:
        region_counts[a.region] = region_counts.get(a.region, 0) + 1
    for r, (w, _) in geo_like.regions.items():
        got = region_counts.get(r, 0) / n
        if abs(got - w) > 0.03:
            problems.append(f"доля региона {r}: {got:.3f} против цели {w:.3f}")

    # доля мусульман (допуск 5 п.п.)
    mus = sum(1 for a in agents if a.religion == "muslim") / n
    if abs(mus - geo_like.muslim_share) > 0.05:
        problems.append(f"доля мусульман {mus:.2f} против цели "
                        f"{geo_like.muslim_share:.2f}")

    # медианный доход в правдоподобном коридоре вокруг цели принципов
    incomes = sorted(a.income for a in agents)
    med = incomes[n // 2]
    target = geo_like.country_median_income()
    if not (0.5 * target <= med <= 2.0 * target):
        problems.append(f"медианный доход {med:,.0f} вне коридора "
                        f"[{0.5 * target:,.0f}; {2.0 * target:,.0f}]")

    # физические диапазоны
    if any(not (18 <= a.age <= 80) for a in agents):
        problems.append("возраст вне диапазона 18–80")
    if any(not (0.0 <= a.risk_aversion <= 1.0) for a in agents):
        problems.append("риск-аверсия вне [0;1]")

    return problems


def check_realism(agents: List[AgentProfile],
                  principles: DistributionPrinciples,
                  drafts: List[ScenarioDraft],
                  base: MaterialBase) -> RealismReport:
    """Алгоритм 10: агенты — против принципов А8, сценарии — против базы А4."""
    agent_problems = _check_agents(agents, principles)

    approved = 0
    rejected = 0
    for d in drafts:
        reasons: List[str] = []
        # вопрос базе Алгоритма 4: существуют ли такие данные/прогнозы?
        if not base.supports(d.based_on):
            missing = [r for r in d.based_on if not base.contains(r)] or ["—"]
            reasons.append(
                "сценарий не подтверждён базой данных Алгоритма 4 "
                f"(нет в найденном: {', '.join(missing)}) — признан выдуманным")
        # физическая осмысленность сценария
        if abs(d.scenario.price_change) > config.DEVIATION_UNLIKELY:
            reasons.append(
                f"отклонение {d.scenario.price_change:+.0%} — класс «чёрный "
                f"лебедь» (>70%), не допускается в сценарную сетку (ТЗ 6.3)")
        if d.scenario.price < 0 or d.scenario.payment < 0:
            reasons.append("отрицательная цена/платёж")

        d.approved = not reasons
        d.notes.extend(reasons)
        if d.approved:
            approved += 1
        else:
            rejected += 1

    notes = [
        f"База А4 для проверки: {len(base.materials)} материалов + "
        f"{len(base.facts)} фактов из {base.count_sources()} источников.",
    ]
    # норма покрытия: ~10 источников-материалов на один сценарий
    need_base = config.SOURCES_PER_SCENARIO * len(drafts)
    if len(base.materials) < need_base:
        notes.append(
            f"База материалов мала для {len(drafts)} сценариев: "
            f"{len(base.materials)} < {need_base} "
            f"(норма {config.SOURCES_PER_SCENARIO} источников на сценарий) — "
            f"требуется расширить развёртку А4.")
    else:
        notes.append(
            f"Покрытие базы: {len(base.materials)} материалов на "
            f"{len(drafts)} сценариев — норма "
            f"{config.SOURCES_PER_SCENARIO}:1 соблюдена.")
    if agent_problems:
        notes.append("Агенты: есть замечания — см. agent_checks.")
    else:
        notes.append("Агенты: характеристики соответствуют принципам А8.")
    if rejected:
        notes.append(f"Сценарии: отклонено {rejected} (не подтверждены базой "
                     f"либо физически неосмысленны), одобрено {approved}.")
    else:
        notes.append(f"Сценарии: все {approved} подтверждены базой А4.")

    return RealismReport(
        agents_ok=not agent_problems,
        agent_checks=agent_problems or ["маргиналы в допусках"],
        approved_scenarios=approved,
        rejected_scenarios=rejected,
        notes=notes,
    )
