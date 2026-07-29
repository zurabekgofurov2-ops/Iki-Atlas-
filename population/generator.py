"""Алгоритм 0 — детерминированная генерация синтетической популяции.

Метод (ТЗ 4.1): стратифицированная выборка с калибровкой IPF/IPU поверх seed,
заданного цепочкой условных вероятностей по экономической логике
(регион → возраст → доход → профессия → остальные атрибуты).

Независимая генерация признаков запрещена (даёт нереалистичные комбинации вроде
«пятилетнего предпринимателя с доходом 20 млн»). Здесь совместность обеспечена:

* seed-джойнт по стратам (регион × возрастная полоса × доходная полоса) несёт
  корреляции (богатые регионы и прайм-возраст смещены в верхние доходные полосы);
* IPF подгоняет seed-джойнт к целевым марджиналам, сохраняя корреляции;
* внутри страты атрибуты (точный доход, профессия, брак, дети, религия,
  религиозность, предпринимательство, риск-аверсия) досэмплируются условно.

Полностью детерминирован: одинаковый seed → одинаковая популяция. LLM-токены не
тратятся (ТЗ 4.4).
"""

from __future__ import annotations

import math
import random
from typing import Dict, List, Tuple

from ..geo import GeoProfile, PROFESSIONS
from ..models import AgentProfile

# Доходные полосы: (нижний множитель, верхний множитель, целевая доля).
# Множители — относительно медианного дохода региона.
INCOME_BANDS: List[Tuple[float, float, float]] = [
    (0.20, 0.60, 0.22),
    (0.60, 1.00, 0.30),
    (1.00, 1.80, 0.28),
    (1.80, 3.50, 0.14),
    (3.50, 8.00, 0.06),
]

_PROF_BY_KEY = {p.key: p for p in PROFESSIONS}


def _norm(weights: List[float]) -> List[float]:
    s = sum(weights)
    return [w / s for w in weights] if s > 0 else [1.0 / len(weights)] * len(weights)


def _largest_remainder(shares: List[float], total: int) -> List[int]:
    """Распределение total по долям методом наибольшего остатка (детерминир.)."""
    raw = [s * total for s in shares]
    base = [int(math.floor(x)) for x in raw]
    remainder = total - sum(base)
    fracs = sorted(range(len(raw)), key=lambda i: raw[i] - base[i], reverse=True)
    for i in range(remainder):
        base[fracs[i % len(fracs)]] += 1
    return base


def _band_mid_rel(band: Tuple[float, float, float]) -> float:
    lo, hi, _ = band
    return math.sqrt(lo * hi)  # геометрическая середина полосы


def _seed_joint(geo: GeoProfile) -> Tuple[List[Tuple[str, int, int]], List[float]]:
    """Seed-джойнт по стратам с корреляциями регион↔доход и возраст↔доход."""
    regions = list(geo.regions.keys())
    region_w = {r: geo.regions[r][0] for r in regions}
    country_median = geo.country_median_income()

    strata: List[Tuple[str, int, int]] = []
    weights: List[float] = []
    for r in regions:
        rel_income = geo.region_income_ref(r) / country_median
        for ai, (alo, ahi, aw) in enumerate(geo.age_bands):
            # прайм-возраст (30–50) смещён к более высоким доходам
            age_mid = (alo + ahi) / 2.0
            age_income_pull = math.exp(-((age_mid - 42.0) / 22.0) ** 2)  # 0..1
            for bi, band in enumerate(INCOME_BANDS):
                rel_mid = _band_mid_rel(band)
                # регион с доходом выше медианы тянет массу в верхние полосы
                region_pull = math.exp(-((math.log(rel_mid) - math.log(rel_income))
                                         / 0.9) ** 2)
                age_pull = 1.0 + 0.5 * age_income_pull * (rel_mid - 1.0)
                age_pull = max(age_pull, 0.05)
                w = region_w[r] * aw * band[2] * region_pull * age_pull
                strata.append((r, ai, bi))
                weights.append(w)
    return strata, _norm(weights)


def _ipf(strata: List[Tuple[str, int, int]], weights: List[float],
         geo: GeoProfile, iters: int = 40) -> List[float]:
    """Iterative Proportional Fitting: подгонка джойнта к целевым марджиналам."""
    regions = list(geo.regions.keys())
    t_region = {r: geo.regions[r][0] for r in regions}
    tot = sum(t_region.values())
    t_region = {r: v / tot for r, v in t_region.items()}
    t_age = _norm([aw for _, _, aw in geo.age_bands])
    t_inc = _norm([b[2] for b in INCOME_BANDS])

    w = list(weights)
    for _ in range(iters):
        for target, idx in (
            (t_region, 0), (t_age, 1), (t_inc, 2),
        ):
            # текущие марджиналы по измерению idx
            cur: Dict = {}
            for k, wi in zip(strata, w):
                cur[k[idx]] = cur.get(k[idx], 0.0) + wi
            total = sum(w)
            for i, k in enumerate(strata):
                key = k[idx]
                tgt = target[key] if isinstance(target, dict) else target[key]
                c = cur.get(key, 0.0)
                if c > 0:
                    w[i] *= (tgt * total) / c
    return _norm(w)


def _sample_income(rng: random.Random, region_median: float,
                   band: Tuple[float, float, float]) -> int:
    lo, hi, _ = band
    # логнормальный джиттер внутри полосы вокруг геометрической середины
    mid = _band_mid_rel(band)
    z = rng.gauss(0.0, 0.28)
    rel = mid * math.exp(z)
    rel = min(max(rel, lo), hi)
    return int(round(region_median * rel / 10000.0) * 10000)


def _sample_profession(rng: random.Random, rel_income: float) -> str:
    """Профессия, условная по доходной полосе (высокий доход → IT/финансы)."""
    weights = []
    for p in PROFESSIONS:
        # близость множителя дохода профессии к относительному доходу агента
        d = math.log(max(p.income_mult, 0.05)) - math.log(max(rel_income, 0.05))
        prox = math.exp(-(d / 0.7) ** 2)
        weights.append(p.weight * (0.3 + prox))
    r = rng.random() * sum(weights)
    acc = 0.0
    for p, w in zip(PROFESSIONS, weights):
        acc += w
        if r <= acc:
            return p.key
    return PROFESSIONS[-1].key


def _sample_married(rng: random.Random, age: int) -> bool:
    if age < 22:
        prob = 0.12
    elif age < 30:
        prob = 0.55
    elif age < 45:
        prob = 0.82
    elif age < 60:
        prob = 0.80
    else:
        prob = 0.70
    return rng.random() < prob


def _sample_children(rng: random.Random, age: int, married: bool) -> int:
    if age < 22 or not married:
        base = 0.3
    elif age < 35:
        base = 1.8
    elif age < 55:
        base = 2.6
    else:
        base = 2.2
    # пуассоновская выборка с усечением
    lam = base
    k, p, s = 0, math.exp(-lam), 1.0
    u = rng.random()
    cum = p
    while u > cum and k < 8:
        k += 1
        p *= lam / k
        cum += p
    return k


def _sample_observance(rng: random.Random) -> float:
    """Религиозность мусульманского сегмента ∈ [0,1].

    Смесь: большинство — умеренно религиозные (ядро спроса на халяль по ТЗ/
    engine-spec 2.7), меньшинство — строго соблюдающие и светские.
    """
    u = rng.random()
    if u < 0.15:
        return round(rng.uniform(0.0, 0.25), 2)      # светские
    if u < 0.75:
        return round(rng.uniform(0.35, 0.65), 2)     # умеренные
    return round(rng.uniform(0.7, 1.0), 2)           # строго соблюдающие


def _sample_risk_aversion(rng: random.Random, age: int, profession: str) -> float:
    prof = _PROF_BY_KEY.get(profession)
    vol = prof.volatility if prof else 0.3
    # старше → выше риск-аверсия; нестабильная профессия → выше
    base = 0.35 + 0.30 * ((age - 30) / 40.0) + 0.25 * vol
    val = base + rng.gauss(0.0, 0.12)
    return round(min(max(val, 0.02), 0.98), 2)


def generate_population(geo: GeoProfile, size: int, seed: int) -> List[AgentProfile]:
    """Сгенерировать детерминированную популяцию из ``size`` агентов."""
    rng = random.Random(seed)
    strata, w0 = _seed_joint(geo)
    w = _ipf(strata, w0, geo)
    counts = _largest_remainder(w, size)

    regions = list(geo.regions.keys())
    country_median = geo.country_median_income()
    agents: List[AgentProfile] = []

    for (r, ai, bi), cnt in zip(strata, counts):
        if cnt <= 0:
            continue
        alo, ahi, _ = geo.age_bands[ai]
        band = INCOME_BANDS[bi]
        region_median = geo.region_income_ref(r)
        for _ in range(cnt):
            age = rng.randint(alo, ahi)
            income = _sample_income(rng, region_median, band)
            rel_income = income / country_median
            profession = _sample_profession(rng, rel_income)
            married = _sample_married(rng, age)
            children = _sample_children(rng, age, married)
            is_muslim = rng.random() < geo.muslim_share
            religion = "muslim" if is_muslim else "other"
            observance = _sample_observance(rng) if is_muslim else 0.0
            biz = (age >= 25) and (rng.random() < geo.business_owner_rate *
                                   (2.0 if profession in ("trade", "services") else 1.0))
            risk = _sample_risk_aversion(rng, age, profession)
            agents.append(AgentProfile(
                age=age, income=income, region=r, married=married,
                children=children, religion=religion, profession=profession,
                business_owner=biz, risk_aversion=risk, observance=observance,
            ))

    # перемешать, чтобы порядок не коррелировал со стратой (детерминированно)
    rng.shuffle(agents)
    return agents
