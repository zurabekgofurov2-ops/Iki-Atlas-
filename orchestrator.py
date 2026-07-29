# -*- coding: utf-8 -*-
"""Оркестратор-ядро «ока»: декомпозиция → маршрутизация → сценарии → синтез.

Первый камень универсальной системы принятия решений. На вопрос любой сложности:

1. **Декомпозиция** — разбить вопрос на составные аспекты (слой Claude; без ключа —
   честная эвристика: реальный сценарный прогон экономики + пометка «полная
   декомпозиция требует слоя рассуждения»).
2. **Маршрутизация** — каждый аспект направить в подходящую возможность:
   * ``economy`` — СТИЛИЗОВАННАЯ агентная модель экономики (iki.agents): агенты —
     не только люди, но фирмы/фонды/домохозяйства/организации; политика проходит
     через типы (фирма→занятость→люди→ДХ). Гоняем N сценариев-стратегий.
   * ``adoption`` — детерминированный движок принятия продукта.
   * ``routing`` — безопасный маршрут доставки/эвакуации гражданских (iki.routing).
   * ``impact`` — причинная оценка эффекта политики Y на метрику X: ТОЧНАЯ
     Шепли-атрибуция (iki.causal) поверх стилизованной агентной экономики
     (iki.agents) — «что будет с X при Y» / «как Y повлияет на Z».
   * ``reason`` — рассуждение (Claude) / честный офлайн-ответ.
   * ``data`` — сбор открытых материалов (новости).
3. **Сценарии** — по каждому применимому аспекту прогнать варианты стратегий.
4. **Синтез** — собрать в стратегию С ЯВНОЙ уверенностью по частям и отдельным
   разделом «что НЕ смоделировано».

ЧЕСТНОСТЬ — инвариант. Каждый под-результат помечен, КАК он получен и с какой
уверенностью. Стилизованная модель НИКОГДА не выдаётся за достоверный оракул —
особенно государству. Это исследовательско-сценарный разбор, а не факт о будущем.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

# --------------------------------------------------------------------------
# СТИЛИЗОВАННАЯ агентная модель экономики: N сценариев-стратегий
# --------------------------------------------------------------------------
#: шаблоны «рычагов реформы» — знаковые перт-ходы по корням (стилизация, не факт)
_STRATEGY_LEVERS: List[tuple] = [
    ("Базовый сценарий (без изменений)", {}),
    ("Смягчение монетарной политики (ставка −2 пп)", {"central_bank.policy_rate": -0.02}),
    ("Ужесточение против инфляции (ставка +3 пп)", {"central_bank.policy_rate": 0.03}),
    ("Укрепление доверия к системе", {"market.trust": 0.12}),
    ("Позитивная информационная среда", {"media.sentiment": 0.10}),
    ("Доверие + мягкая ставка", {"market.trust": 0.10, "central_bank.policy_rate": -0.015}),
    ("Снижение инфляции", {"central_bank.inflation_rate": -0.02}),
    ("Конкурентное давление на ставки", {"market.competitor_rate_rel": -0.05}),
    ("Жёсткая стабилизация (ставка+, инфляция−)",
     {"central_bank.policy_rate": 0.025, "central_bank.inflation_rate": -0.015}),
    ("Проинвестиционный пакет (доверие+настроение)",
     {"market.trust": 0.08, "media.sentiment": 0.08}),
]


def economy_scenarios(geo: str = "UZ", *, n_scenarios: int = 8,
                      n_persons: int = 800, seed: int = 3) -> Dict[str, Any]:
    """Прогнать N стратегий через СТИЛИЗОВАННУЮ агентную экономику; ранжировать.

    Возвращает по каждому сценарию отклик по типам субъектов и экономический
    индекс, плюс лучший/худший. Это стилизованная модель (агенты и связи —
    упрощение реальной экономики), помечена как таковая.
    """
    from .agents.economy import Economy
    from .agents.kinds import register_all
    from .agents.generate import generate_economy
    from .engine.products import get_product
    from .models import Scenario

    register_all()
    ents = generate_economy(geo, n_persons=n_persons, seed=seed,
                            n_firms=max(8, n_persons // 40))
    econ = Economy(ents)
    product = get_product("consumer_credit")            # нейтральная линза
    base = Scenario(product=product.family, product_ref="consumer_credit",
                    features={})

    strategies = _STRATEGY_LEVERS[:max(1, min(n_scenarios, len(_STRATEGY_LEVERS)))]
    runs: List[Dict[str, Any]] = []
    for name, roots in strategies:
        agg = econ.simulate(base, product, roots=roots or None)
        runs.append({
            "strategy": name,
            "levers": roots,
            "economy_index": agg["economy_index"],
            "by_kind": {k: {"adopt_rate": v["adopt_rate"],
                            "mean_propensity": v["mean_propensity"], "n": v["n"]}
                        for k, v in agg["by_kind"].items()},
        })
    runs.sort(key=lambda r: -r["economy_index"])
    return {
        "method": "стилизованная агентная модель экономики (iki.agents)",
        "n_entities": econ.entities.__len__(),
        "n_scenarios": len(runs),
        "actor_kinds": sorted({e.kind for e in econ.entities}),
        "best": runs[0], "worst": runs[-1], "runs": runs,
        "confidence": "средняя-низкая: модель СТИЛИЗОВАНА (упрощение реальной "
                      "экономики), результат — сценарный перебор «что если», не "
                      "факт о будущем",
        "label": "stylized_simulation",
    }


# --------------------------------------------------------------------------
# ПРИЧИННАЯ АТРИБУЦИЯ: точная Шепли-декомпозиция эффекта политики на метрику
# --------------------------------------------------------------------------
#: разумные границы величины политики — вне диапазона тихо обрезаем, не
#: придумываем произвольно большую интервенцию
_ROOT_CLAMPS: Dict[str, tuple] = {
    "central_bank.inflation_rate": (-0.10, 0.10),
    "central_bank.policy_rate": (-0.10, 0.10),
    "price_change": (-0.5, 0.5),
    "market.competitor_rate_rel": (0.5, 2.0),
    "media.sentiment": (-1.0, 1.0),
    "market.trust": (0.0, 1.0),
}


def _clamp_policy_roots(policy_roots: Optional[Dict[str, float]]) -> Dict[str, float]:
    """Оставить только канонические руты (iki.causal.graph.ROOT_KEYS), зажать
    величину в разумный диапазон; неизвестные ключи молча отбрасываются."""
    out: Dict[str, float] = {}
    for k, v in (policy_roots or {}).items():
        if k not in _ROOT_CLAMPS:
            continue
        lo, hi = _ROOT_CLAMPS[k]
        out[k] = max(lo, min(hi, float(v)))
    return out


def impact_scenarios(question: str, geo: str = "UZ", *,
                     policy_roots: Optional[Dict[str, float]] = None,
                     target_metric: str = "economy_index",
                     n_persons: int = 800, seed: int = 3) -> Dict[str, Any]:
    """Точная Шепли-атрибуция эффекта политики Y на метрику X — ДВА среза.

    ``person_adoption`` — доля «да» одной популяции (iki.causal.attribution
    поверх верифицированного движка принятия решения — как раньше, без
    изменений). ``economy_aggregate`` — та же ТОЧНАЯ атрибуция, но метрика —
    ``target_metric`` гетерогенной экономики (iki.agents.economy.Economy.
    eval_world), включая рекалибровку по рыночным рутам. Оба среза — точная
    арифметика Шепли (Σφ = Δ), но остаются дележом ВНУТРИ стилизованной
    модели, а не измерением реальной экономики.

    Без ``policy_roots`` — ValueError: без явной политики (или слоя
    рассуждения, который её извлечёт из вопроса) причинную атрибуцию честно
    не построить — платформа не гадает вектор интервенции по тексту офлайн.
    """
    factual_roots = _clamp_policy_roots(policy_roots)
    if not factual_roots:
        raise ValueError("impact_scenarios требует непустой policy_roots (хотя бы "
                         "один из канонических рутов) — без явной политики "
                         "причинную атрибуцию честно не построить")

    from .agents.economy import Economy, METRIC_REGISTRY
    from .agents.generate import generate_economy
    from .agents.kinds import register_all
    from .causal.attribution import attribute
    from .engine.products import get_product
    from .geo import get_geography
    from .models import Scenario
    from .population.generator import generate_population

    register_all()
    product = get_product("consumer_credit")            # нейтральная линза
    base_scenario = Scenario(product=product.family, product_ref="consumer_credit",
                             features={})
    geography = get_geography(geo)
    income_ref_map = {r: info[1] for r, info in geography.regions.items()}

    person_agents = generate_population(geography, n_persons, seed)
    person_res = attribute(person_agents, base_scenario, product, factual_roots,
                           income_ref_map)

    metric_fn = METRIC_REGISTRY.get(target_metric, METRIC_REGISTRY["economy_index"])
    ents = generate_economy(geo, n_persons=n_persons, seed=seed,
                            n_firms=max(8, n_persons // 40))

    def _econ_eval(sub, world):
        return Economy(sub).eval_world(base_scenario, product, world,
                                       metric_fn=metric_fn,
                                       income_ref_map=income_ref_map)

    econ_res = attribute(ents, base_scenario, product, factual_roots,
                         income_ref_map, world_eval_fn=_econ_eval,
                         metric_key=target_metric)

    return {
        "target_metric": target_metric,
        "policy_roots": factual_roots,
        "person_adoption": person_res.to_dict(),
        "economy_aggregate": econ_res.to_dict(),
        "method": "точная Шепли-атрибуция (iki.causal) поверх стилизованной "
                 "агентной экономики (iki.agents)",
        "confidence": "экзогенные руты — точный дележ; рыночные руты (доверие/"
                     "настроение/конкурент) — pinned (частная производная при "
                     "фиксированном равновесии), не факт о будущем",
    }


# --------------------------------------------------------------------------
# Декомпозиция / маршрутизация / синтез
# --------------------------------------------------------------------------
def _reasoning_available(analyst: Any) -> bool:
    return getattr(analyst, "name", "") == "anthropic" and hasattr(analyst, "_ask")


#: канонические руты причинного графа (iki.causal.graph.ROOT_KEYS) — единственные
#: ключи, которые Claude может использовать в policy_roots для kind='impact'
_IMPACT_ROOT_KEYS = ("central_bank.inflation_rate", "central_bank.policy_rate",
                    "price_change", "market.competitor_rate_rel",
                    "media.sentiment", "market.trust")

_DECOMPOSE_SYSTEM = (
    "Ты — оркестратор платформы Iki. Разбей вопрос на 2–5 СОСТАВНЫХ аспектов и для "
    "каждого укажи, чем его решать. Разрешённые типы (kind): "
    "'economy' (стилизованная агентная модель экономики: банки/фирмы/домохозяйства/"
    "госорганы), 'adoption' (модель принятия продукта населением), 'routing' "
    "(безопасный маршрут доставки/эвакуации гражданских — обход опасных участков), "
    "'impact' (причинная оценка: что будет с метрикой X при условии/политике Y — "
    "точная Шепли-атрибуция; для 'impact' ОБЯЗАТЕЛЬНО добавь поле \"policy_roots\": "
    "{ключ: величина}, используя ТОЛЬКО эти ключи: " + ", ".join(_IMPACT_ROOT_KEYS) +
    "), 'reason' (экспертное рассуждение), 'data' (нужны свежие данные/новости). "
    "Верни СТРОГИЙ JSON: {\"aspects\":[{\"text\":..., \"kind\":..., \"why\":..., "
    "\"policy_roots\":{}}, ...]}."
)


def decompose(question: str, geo: str, analyst: Any) -> List[Dict[str, str]]:
    """Разбить вопрос на аспекты. Claude — если есть ключ; иначе честная эвристика."""
    if _reasoning_available(analyst):
        try:
            raw = analyst._ask(_DECOMPOSE_SYSTEM,
                               json.dumps({"geo": geo, "question": question},
                                          ensure_ascii=False), max_tokens=900)
            data = analyst._extract_json(raw)
            out = []
            for a in data.get("aspects", [])[:5]:
                kind = str(a.get("kind", "reason"))
                if kind not in ("economy", "adoption", "routing", "impact",
                               "reason", "data"):
                    kind = "reason"
                item = {"text": str(a.get("text", "")).strip(),
                        "kind": kind, "why": str(a.get("why", "")).strip()}
                if kind == "impact":
                    raw_roots = a.get("policy_roots") or {}
                    item["policy_roots"] = {
                        k: float(v) for k, v in raw_roots.items()
                        if k in _IMPACT_ROOT_KEYS and isinstance(v, (int, float))}
                out.append(item)
            if out:
                return out
        except Exception:
            pass
    # офлайн-эвристика: реальный экономический прогон + честная пометка
    return [
        {"text": question, "kind": "economy",
         "why": "прогон через стилизованную агентную экономику (эвристический "
                "маршрут без слоя рассуждения)"},
        {"text": "полная декомпозиция по аспектам", "kind": "reason",
         "why": "требует слоя рассуждения (ANTHROPIC_API_KEY)"},
    ]


def _run_aspect(aspect: Dict[str, str], geo: str, analyst: Any,
                n_scenarios: int) -> Dict[str, Any]:
    kind = aspect["kind"]
    if kind == "economy":
        try:
            econ = economy_scenarios(geo, n_scenarios=n_scenarios)
            return {"aspect": aspect["text"], "kind": kind,
                    "method": econ["method"], "confidence": econ["confidence"],
                    "label": "stylized_simulation",
                    "best_strategy": econ["best"]["strategy"],
                    "actor_kinds": econ["actor_kinds"],
                    "n_scenarios": econ["n_scenarios"], "scenarios": econ["runs"]}
        except Exception as e:
            return {"aspect": aspect["text"], "kind": "reason",
                    "method": "не удалось построить модель — рассуждение",
                    "confidence": "низкая", "note": str(e), "label": "fallback"}
    if kind == "routing":
        # безопасная доставка/эвакуация: реальный расчёт маршрута. Без переданной
        # сети — на демо-сети (движок реальный, данные-пример; реальные дороги+
        # угрозы подключаются данными/суверенным контуром). Честно помечаем.
        try:
            from .routing import plan_safe_delivery, sample_network
            net = sample_network()
            plan = plan_safe_delivery(net, "DEPOT", "TARGET", k=3)
            return {"aspect": aspect["text"], "kind": kind,
                    "method": "движок безопасной маршрутизации (обход опасных участков)",
                    "confidence": "расчёт на ДЕМО-сети — реальные дороги/угрозы "
                                  "подключаются данными", "label": "routing_sample",
                    "safest": plan["safest"], "fastest": plan["fastest"],
                    "alternatives_n": len(plan["alternatives"])}
        except Exception as e:
            return {"aspect": aspect["text"], "kind": "reason", "label": "fallback",
                    "method": "маршрутный движок недоступен — рассуждение",
                    "confidence": "низкая", "note": str(e)}
    if kind == "impact":
        # причинная оценка эффекта политики: точная Шепли-атрибуция (iki.causal)
        # поверх стилизованной агентной экономики. Без policy_roots (Claude их не
        # вернул/офлайн) честно проваливаемся в рассуждение — не гадаем вектор
        # интервенции по одному тексту.
        try:
            res = impact_scenarios(aspect["text"], geo,
                                   policy_roots=aspect.get("policy_roots"))
            return {"aspect": aspect["text"], "kind": kind,
                    "method": res["method"], "confidence": res["confidence"],
                    "label": "causal_attribution",
                    "target_metric": res["target_metric"],
                    "policy_roots": res["policy_roots"],
                    "person_adoption": res["person_adoption"],
                    "economy_aggregate": res["economy_aggregate"]}
        except Exception as e:
            return {"aspect": aspect["text"], "kind": "reason", "label": "fallback",
                    "method": "причинная модель недоступна — рассуждение",
                    "confidence": "низкая", "note": str(e)}
    if kind == "data":
        from .reason import _news_context
        heads = _news_context(aspect["text"], geo)
        return {"aspect": aspect["text"], "kind": kind,
                "method": "открытые новости (Google News RSS)",
                "confidence": "данные, не прогноз", "label": "data",
                "headlines": heads}
    if kind == "adoption":
        # принятие продукта — существующий движок через честный роутер
        from .reason import route_question
        r = route_question(aspect["text"], geo, explicit_product=False)
        return {"aspect": aspect["text"], "kind": kind,
                "method": "маршрут в движок принятия продукта",
                "confidence": "зависит от распознавания продукта",
                "route": r["route"], "label": "route"}
    # reason
    if _reasoning_available(analyst):
        try:
            sysmsg = ("Ты — эксперт-аналитик Iki. Дай КОНКРЕТНЫЙ разбор аспекта и "
                      "рекомендации. Это РАССУЖДЕНИЕ, не симуляция. Верни JSON: "
                      "{\"finding\":..., \"recommendations\":[...]}.")
            raw = analyst._ask(sysmsg, json.dumps(
                {"geo": geo, "aspect": aspect["text"]}, ensure_ascii=False), 800)
            d = analyst._extract_json(raw)
            recs = d.get("recommendations")
            return {"aspect": aspect["text"], "kind": kind, "method": "рассуждение (Claude)",
                    "confidence": "рассуждение, не расчёт", "label": "reasoning",
                    "finding": str(d.get("finding", "")).strip(),
                    "recommendations": [str(x) for x in recs] if isinstance(recs, list) else []}
        except Exception:
            pass
    return {"aspect": aspect["text"], "kind": kind,
            "method": "рассуждение недоступно офлайн",
            "confidence": "—", "label": "unavailable",
            "finding": "Этот аспект требует слоя рассуждения (ANTHROPIC_API_KEY): "
                       "без ключа платформа его не выдумывает."}


def _synthesize(question: str, results: List[Dict[str, Any]],
                analyst: Any) -> Dict[str, Any]:
    not_modeled = [r["aspect"] for r in results
                   if r.get("label") in ("unavailable", "fallback")]
    if _reasoning_available(analyst):
        try:
            sysmsg = ("Ты — оркестратор Iki. Собери из под-результатов аспектов ОДНУ "
                      "связную стратегию с приоритетами. Честно: где расчёт модели, "
                      "где рассуждение. Верни JSON: {\"strategy\":..., "
                      "\"priority_steps\":[...], \"caveats\":[...]}.")
            raw = analyst._ask(sysmsg, json.dumps(
                {"question": question, "results": results}, ensure_ascii=False)[:6000],
                max_tokens=1200)
            d = analyst._extract_json(raw)
            return {"strategy": str(d.get("strategy", "")).strip(),
                    "priority_steps": [str(x) for x in (d.get("priority_steps") or [])],
                    "caveats": [str(x) for x in (d.get("caveats") or [])],
                    "not_modeled": not_modeled, "synthesis_by": "claude"}
        except Exception:
            pass
    # офлайн-синтез: собрать из лучших сценариев экономики
    steps: List[str] = []
    for r in results:
        if r.get("kind") == "economy" and r.get("best_strategy"):
            steps.append(f"По стилизованной модели экономики лучший из "
                         f"{r.get('n_scenarios')} сценариев: «{r['best_strategy']}».")
        elif r.get("kind") == "impact" and r.get("economy_aggregate"):
            agg = r["economy_aggregate"]
            phi = agg.get("phi") or {}
            top = max(phi, key=lambda k: abs(phi[k])) if phi else None
            steps.append(
                f"Причинная атрибуция: эффект политики на "
                f"{r.get('target_metric')} = {agg.get('total_effect')}" +
                (f"; главный фактор — «{top}»." if top else "."))
    return {
        "strategy": "Сводка по составным аспектам (офлайн-синтез без слоя рассуждения).",
        "priority_steps": steps,
        "caveats": ["Экономическая часть — СТИЛИЗОВАННАЯ модель, сценарный перебор, "
                    "не факт о будущем.",
                    "Причинная атрибуция — точный Шепли-дележ ВНУТРИ стилизованной "
                    "модели, не измерение реальной экономики.",
                    "Полный синтез с приоритетами даёт слой рассуждения (ключ Claude)."],
        "not_modeled": not_modeled, "synthesis_by": "offline",
    }


def orchestrate(question: str, geo: str = "UZ", *, analyst: Any = None,
                n_scenarios: int = 8) -> Dict[str, Any]:
    """Полный проход «ока»: декомпозиция → маршрутизация → сценарии → синтез."""
    from .analyst.factory import get_analyst
    analyst = analyst if analyst is not None else get_analyst()
    aspects = decompose(question, geo, analyst)
    results = [_run_aspect(a, geo, analyst, n_scenarios) for a in aspects]
    synthesis = _synthesize(question, results, analyst)
    return {
        "mode": "orchestrated",
        "question": question, "geo": geo,
        "reasoning_enabled": _reasoning_available(analyst),
        "aspects": aspects,
        "results": results,
        "synthesis": synthesis,
        "disclaimer": "Это оркестрированный РАЗБОР: часть — стилизованные модельные "
                      "сценарии, часть — причинная Шепли-атрибуция эффекта политики "
                      "поверх стилизованной модели, часть — рассуждение, часть — "
                      "данные. Каждый блок помечен, КАК получен и с какой "
                      "уверенностью. Это НЕ достоверный прогноз и НЕ замена "
                      "экспертизы — инструмент поддержки решения.",
    }


__all__ = ["orchestrate", "decompose", "economy_scenarios", "impact_scenarios"]
