"""Оркестрация полного цикла обработки отчёта (ТЗ 2.1, 14 модулей).

Сквозной поток:

  приём вводных → Ф1 внешний контур → Алгоритм 0 популяция →
  Алгоритм 1 (+Ф2 реализм) → Ф3 вопрос → ЧЯ№1 → Алгоритм 2 →
  [платные тарифы: Ф4 «а если» → ЧЯ№2 → Алгоритм 2 (повтор) →
   Ф5 гипотезы → Алгоритм 3 → ЧЯ№3 → Алгоритм 4] →
  Ф6 документ → Алгоритм 5 (КК) → Алгоритм 6 (повтор при отриц. вердикте) → выдача

Claude участвует ровно в шести точках (Ф1–Ф6). Все чёрные ящики — один и тот же
детерминированный движок на разных сценариях; решение за агента Claude не считает
никогда (ТЗ 1.1).

Бесплатный тариф (ТЗ 7.2): активны только Функции 1, 2, 3, 6 — цикл «а если» и
проверка гипотез пропускаются (короткий документ).
"""

from __future__ import annotations

import math
import random
import time
from typing import Any, Dict, List, Optional

from . import config
from .algorithms.aggregate import aggregate
from .algorithms.distribute import run_distribution
from .algorithms.document_tests import test_hypotheses
from .algorithms.qc import quality_control
from .algorithms.repeat import should_repeat
from .analyst.base import Analyst
from .analyst.factory import get_analyst
from .engine.engine import decide_many
from .engine.products import get_product
from .engine.calibration import calibrate_product
from .engine.dynamics import simulate_dynamics
from .engine.social import build_graph
from .engine.survey import run_survey
from .geo import get_geography
from .intake.a4_search import MaterialBase
from .intake.a8_principles import build_principles
from .intake.a9_generate import build_scenarios
from .intake.a10_realism import check_realism
from .intake.chain import IntakeChain
from .models import Aggregate, Hypothesis, Report
from .population.library import PopulationLibrary
from .tariffs import get_tier


class Pipeline:
    """Конвейер обработки одного отчёта."""

    def __init__(self, analyst: Optional[Analyst] = None,
                 library: Optional[PopulationLibrary] = None,
                 intake_provider=None):
        self.analyst = analyst or get_analyst()
        self.library = library or PopulationLibrary()
        # поисковый провайдер Модуля 1 (None → сетевой, поиск с нуля;
        # офлайн-базы нет; в тестах инъецируется стенд сети)
        self.intake_provider = intake_provider

    def run(self, geo: str, tier: str, product_ref: str, decision_text: str,
            user_inputs: Optional[Dict[str, Any]] = None,
            sample_size: Optional[int] = None,
            seed: Optional[int] = None,
            trace: Optional[List[Dict[str, Any]]] = None,
            decision_mode: Optional[bool] = None,
            reactive: Optional[bool] = None,
            accuracy: Optional[bool] = None,
            learning: Optional[bool] = None,
            causal: Optional[bool] = None,
            brain: Optional[bool] = None,
            market_competitors: Optional[int] = None) -> Report:
        """Выполнить полный цикл и вернуть готовый отчёт.

        :param trace: если передан список — в него дописываются шаги пайплайна
                      (для .html-визуализации графа процесса).
        :param decision_mode: режим Decision Intelligence — записать прогноз в
                      неэфемерный леджер и собрать объект Decision (Фаза 0). При
                      ``None`` берётся из окружения (``config.decision_mode_default``);
                      по умолчанию ВЫКЛЮЧЕН → поток и выдача байт-в-байт прежние.
        :param reactive: реактивная динамика рынка (Фаза 1) — многопериодное
                      равновесие с ответом конкурентов/СМИ/регулятора вместо
                      одношаговой диффузии. Применяется только если флаг включён
                      И тариф имеет право (``TierSpec.reactive_dynamics``). При
                      ``None`` берётся из окружения (``config.reactive_default``);
                      по умолчанию ВЫКЛЮЧЕН → блок динамики байт-в-байт прежний.
        """
        user_inputs = user_inputs or {}
        if decision_mode is None:
            decision_mode = config.decision_mode_default()
        if reactive is None:
            reactive = config.reactive_default()
        if accuracy is None:
            accuracy = config.accuracy_default()
        if learning is None:
            learning = config.learning_default()
        if causal is None:
            causal = config.causal_default()
        if brain is None:
            brain = config.brain_default()
        geo_profile = get_geography(geo)  # гейт гео-ограничений (ТЗ 10.3)
        tier_spec = get_tier(tier)
        reactive_on = bool(reactive) and tier_spec.reactive_dynamics
        accuracy_on = bool(accuracy) and tier_spec.accuracy_intervals

        # Фаза 3: пиннинг активной версии выученных приоров на весь прогон —
        # инференс не видит параллельную публикацию тренера (детерминизм цел).
        # При выключенном флаге/пустой истории — нейтраль → калибровка прежняя.
        learned_priors = None
        if learning:
            from .decision.learned import LearnedStore
            learned_priors = LearnedStore().load_active(geo, product_ref)
        functions = tier_spec.enabled_functions
        sample_size = sample_size or tier_spec.default_agents
        sample_size = min(sample_size, config.MAX_AGENTS)  # потолок 1,5 млн
        product = get_product(product_ref)
        income_ref_map = {r: info[1] for r, info in geo_profile.regions.items()}

        def log(step: str, detail: Dict[str, Any]) -> None:
            if trace is not None:
                trace.append({"step": step, **detail})

        # -- Модуль 1: цепочка приёма (интейк-Алгоритмы 1–7) ----------------
        # Разбор запроса → аудит пробелов → поиск С НУЛЯ из сети под этот
        # запрос (офлайн-базы нет; пустая выдача расширяет тему «около неё»)
        # → верификация → достаточность → машинный вид. Без LLM.
        intake = IntakeChain(provider=self.intake_provider).run(
            geo, decision_text, user_inputs, product_ref=product_ref
        )
        external = intake.machine_input.to_external_contour()
        log("Ф1: внешний контур (цепочка приёма, А1–А7)",
            {"source": external.get("source"),
             "sufficient": intake.sufficiency.sufficient,
             "facts": len(intake.facts),
             "rounds": intake.search_rounds})

        # -- Модуль 2: Алгоритм 0 — популяция (библиотека по географии) -----
        # Если в запросе назван конкретный город/регион («в Навои»), анализ
        # фокусируется на населении этого региона: берём пул побольше и
        # отбираем агентов региона (доля региона в стране мала).
        region_focus = intake.query.region_hint
        if region_focus and region_focus in geo_profile.regions:
            pool = self.library.get(
                geo, min(sample_size * 10, config.MAX_AGENTS), seed)
            agents = [a for a in pool if a.region == region_focus][:sample_size]
            if not agents:  # страховка — не оставляем анализ пустым
                agents = pool[:sample_size]
                region_focus = ""
            log("Алгоритм 0: популяция (фокус на регионе)",
                {"region": region_focus, "n": len(agents)})
        else:
            region_focus = ""
            agents = self.library.get(geo, sample_size, seed)
        marginals = (self.library.meta(geo) or {}).get("marginals", {})
        log("Алгоритм 0: популяция", {"n": len(agents)})

        # Выборка для графа процесса (ТЗ 9) выбирается один раз, до прогона
        # сценариев — иначе на каждом кадре анимации были бы РАЗНЫЕ агенты,
        # и переход между сценариями не читался бы как «то же население
        # реагирует по-другому», а как случайная пересборка графа.
        sample_idx = _pick_sample_indices(len(agents), seed)
        sample_profiles = [agents[i] for i in sample_idx]

        # -- Модуль 3: Алгоритм 1 — распределение + Функция 2 (реализм) ------
        dist = run_distribution(self.analyst, _placeholder_scenario(product_ref),
                                marginals, len(agents), geo)
        realism = dist["realism"]
        log("Алгоритм 1 + Ф2: контроль реализма", {"approved": realism.get("approved")})

        # -- Калибровка движка Stage 1–2 (engine-spec 7) — ДЛЯ ВСЕХ ТАРИФОВ.
        # Коэффициенты продукта подстраиваются под текущий макрорежим страны
        # (инфляция, ставка ЦБ) по данным сети; Stage 2 валидирует бэктестом.
        # Дальше весь движок (опрос, гипотезы, динамика) работает на
        # откалиброванном продукте.
        product, calib = calibrate_product(
            product, intake.machine_input.numeric,
            source=external.get("source") or "данные сети (А4)",
            learned=learned_priors)
        calibration = calib.to_dict()
        log("Калибровка Stage 1-2 (все тарифы)",
            {"price_mult": calibration["price_mult"],
             "risk_mult": calibration["risk_mult"],
             "accuracy": calibration["directional_accuracy"]})

        # -- Функция 3: вопрос для Чёрного ящика №1 ------------------------
        base_scenario = self.analyst.frame_question(
            decision_text, product_ref, geo, external, user_inputs
        )
        log("Ф3: вопрос для ЧЯ№1", {"dp": base_scenario.price_change,
                                     "features": base_scenario.features})

        # -- А8-А10: сценарная база — ТОЛЬКО из данных, найденных А4 в сети.
        # А9 строит 50+ сценариев (config.SCENARIOS_MIN), каждый со ссылками
        # based_on на конкретные материалы/факты базы; А10 спрашивает базу
        # «существуют ли такие данные?» и отсеивает выдуманное.
        material_base = MaterialBase(facts=intake.facts,
                                     materials=intake.materials)
        # число собранных материалов — для описания процесса в интерфейсе
        external["materials_count"] = len(intake.materials)
        external["sources_count"] = material_base.count_sources()
        principles_a8 = build_principles(intake.machine_input, intake.task)
        scenario_drafts = build_scenarios(intake.task, intake.machine_input,
                                          material_base, base_scenario)
        realism_a10 = check_realism(agents, principles_a8, scenario_drafts,
                                    material_base)
        log("А8-А10: сценарная база на данных сети",
            {"scenarios": len(scenario_drafts),
             "approved": realism_a10.approved_scenarios,
             "rejected": realism_a10.rejected_scenarios,
             "materials": len(material_base.materials)})

        aggregates: List[Aggregate] = []
        hypotheses: List[Hypothesis] = []
        agent_frames: List[Dict[str, Any]] = []
        iterations = 0
        social_graph = None  # граф связей строится один раз на прогон
        survey_protocol: Dict[str, Any] = {}

        # ---- цикл A2..A5 с возможным повтором по Алгоритму 6 --------------
        while True:
            iterations += 1

            # Чёрный ящик №1 — опрос: вопрос → личные ответы → волны
            # социального влияния (граф: работа/окружение/соцсети) →
            # причина у каждого агента. Процесс виден в протоколе.
            if social_graph is None:
                social_graph = build_graph(agents, seed or 0)
            survey = run_survey(agents, base_scenario, product,
                                income_ref_map, seed=seed or 0,
                                graph=social_graph)
            bb1 = survey.decisions
            survey_protocol = survey.protocol()
            log("ЧЯ№1: опрос (граф связей + волны влияния)",
                {"question": survey.question,
                 "network": survey.network_stats,
                 "waves": [vars(w) for w in survey.waves],
                 "flipped": survey.flipped_total})
            agg1 = aggregate(agents, bb1, income_ref_map, label="После ЧЯ№1")
            aggregates = [agg1]
            log("ЧЯ№1 + Алгоритм 2", {"yes_rate": agg1.yes_rate})
            base_frame = _frame_from_decisions(
                sample_profiles, [bb1[i] for i in sample_idx], "Базовый сценарий")
            agent_frames = [base_frame]
            frame_sigs = {_frame_sig(base_frame)}

            # Платные тарифы: цикл «а если» и проверка гипотез (Функции 4, 5)
            if 4 in functions and 5 in functions:
                # Функция 4 — «а если…?»
                whatif = self.analyst.frame_what_if(base_scenario, agg1)
                bb2 = decide_many(agents, whatif, product, income_ref_map)
                agg2 = aggregate(agents, bb2, income_ref_map, label="После ЧЯ№2 (а если)")
                aggregates.append(agg2)
                log("Ф4 + ЧЯ№2 + Алгоритм 2", {"yes_rate": agg2.yes_rate,
                                                "whatif": whatif.description})
                agent_frames.append(_frame_from_decisions(
                    sample_profiles, [bb2[i] for i in sample_idx],
                    _capitalize(whatif.description) or "А если: уточнённые условия"))
                if _frame_sig(agent_frames[-1]) in frame_sigs:
                    agent_frames.pop()  # визуально идентичен уже показанному
                else:
                    frame_sigs.add(_frame_sig(agent_frames[-1]))

                # Функция 5 — гипотезы: вся сценарная база Алгоритма 9. Условия
                # (рассрочка/льготный/залог) теперь зависят от семейства продукта
                # (a9_generate: кредитные — только кредиту), а не лепятся к любому
                # запросу; каждый сценарий несёт ссылку на материал сети А4.
                hypotheses = _hypotheses_from_drafts(scenario_drafts)
                # Чёрный ящик №3 + Алгоритм 4 — проверка и документирование
                hypotheses = test_hypotheses(
                    agents, hypotheses, product, agg1.yes_rate, income_ref_map
                )
                log("Ф5 + Алгоритм 3 + ЧЯ№3 + Алгоритм 4",
                    {"hypotheses": len(hypotheses),
                     "supported": sum(1 for h in hypotheses if h.supported)})
                # Кадры анимации по гипотезам — дёшево пересчитаны ТОЛЬКО на
                # подвыборке графа (агрегаты Алгоритма 4 посчитаны выше на
                # полной выборке и от этого не зависят). Подтверждённые
                # гипотезы первыми; максимум 6 УНИКАЛЬНЫХ кадров — дубликаты
                # решений (сценарий совпал с уже показанным) пропускаются,
                # иначе шаг степпера «ничего не меняет» на глазах у клиента.
                added = 0
                for h in sorted(hypotheses, key=lambda h: not h.supported):
                    if added >= 6:
                        break
                    h_decisions = decide_many(sample_profiles, h.scenario, product,
                                              income_ref_map)
                    fr = _frame_from_decisions(
                        sample_profiles, h_decisions,
                        "Гипотеза: " + _trim(h.statement, 60))
                    sig = _frame_sig(fr)
                    if sig in frame_sigs:
                        continue
                    frame_sigs.add(sig)
                    agent_frames.append(fr)
                    added += 1

            # Функция 6 — документ с рекомендациями
            context = {"geo": geo, "tier": tier, "product_ref": product_ref,
                       "decision_text": decision_text, "user_inputs": user_inputs}
            # предварительный вердикт нужен для текста документа
            pre_verdict = quality_control(base_scenario, external, realism)
            doc = self.analyst.write_document(
                context, aggregates, hypotheses,
                {"deviation_class": pre_verdict.deviation_class}, external
            )
            log("Ф6: документ", {"verdict_word": doc.get("verdict_word")})

            # Алгоритм 5 — контроль качества (три блока)
            verdict = quality_control(base_scenario, external, realism)
            log("Алгоритм 5: контроль качества",
                {"passed": verdict.passed, "deviation_class": verdict.deviation_class})

            # Алгоритм 6 — решение о повторе цикла
            if not should_repeat(verdict, iterations):
                log("Алгоритм 6: цикл завершён", {"iterations": iterations})
                break
            log("Алгоритм 6: повтор цикла", {"iterations": iterations})

        # Данные для живой карты браузера: каждый агент выборки (до
        # config.MAP_AGENTS_CAP) с решением и причиной из опроса ЧЯ№1
        map_agents = []
        cap = config.MAP_AGENTS_CAP
        for a, d in zip(agents[:cap], bb1[:cap]):
            map_agents.append([
                a.age, a.income, a.region, 1 if a.married else 0, a.children,
                a.religion, a.profession, a.observance,
                d.decision, d.confidence, d.key_term, d.key_factor,
            ])

        # -- Динамика во времени (engine-spec 8) ---------------------------
        # Развилка за флагом reactive_on (гейт тарифа). ВЫКЛ (по умолчанию и на
        # free/basic) → прежняя одношаговая диффузия базового решения по
        # соц-графу, байт-в-байт. ВКЛ (платные тарифы) → реактивное равновесие:
        # конкуренты отвечают best-response, СМИ/доверие эволюционируют,
        # регулятор срабатывает по порогам; прогноз становится равновесной
        # долей ПОСЛЕ ответа рынка, а не мгновенным снимком.
        if reactive_on:
            from .engine.reactive import (simulate_reactive, firms_from_intake,
                                          project_to_dynamics_dict,
                                          reactive_period_scenarios)
            from .engine.market_models import MarketConfig
            mcfg = MarketConfig()
            # структура рынка: пользователь может задать число конкурентов на
            # запрос → гетерогенная олигополия. None → прежняя дуополия (байт-в-байт).
            rnum = dict(intake.machine_input.numeric)
            try:                                   # клиентский параметр — не доверяем
                mc = int(market_competitors) if market_competitors is not None else 0
            except (TypeError, ValueError):
                mc = 0                             # мусорное значение → прежняя дуополия
            if mc >= 1:
                rnum["market.n_competitors"] = mc
            init_state, firms, regulator = firms_from_intake(
                rnum, intake.materials, product,
                base_scenario, mcfg, reactive_on=True)
            eq = simulate_reactive(agents, base_scenario, product, init_state,
                                   firms, regulator, mcfg, income_ref_map,
                                   graph=social_graph, seed=seed or 0)
            dynamics = project_to_dynamics_dict(eq)
            # реактивная динамика видна в графе процесса: кадры-срезы периодов
            for label, scen in reactive_period_scenarios(
                    base_scenario, eq, mcfg, firms, init_state.trust, product):
                decs = decide_many(sample_profiles, scen, product, income_ref_map)
                agent_frames.append(_frame_from_decisions(sample_profiles, decs, label))
            log("Реактивная динамика рынка (равновесие)",
                {"type": eq.equilibrium_type, "static": eq.static_demand,
                 "equilibrium": eq.equilibrium_demand, "peak": eq.peak_demand,
                 "converged_at": eq.equilibrium_period,
                 "prices_star": eq.prices_star, "nash_gap": eq.nash_gap})
        else:
            # Многопериодная диффузия базового решения по социальному графу
            # (сарафанное радио) — на той же выборке и графе, что и опрос.
            dyn = simulate_dynamics(agents, base_scenario, product,
                                    income_ref_map, graph=social_graph,
                                    seed=seed or 0)
            dynamics = dyn.to_dict()
            log("Динамика во времени (сетевые эффекты)",
                {"initial": dynamics["initial_yes"], "final": dynamics["final_yes"],
                 "network_delta": dynamics["network_delta"],
                 "converged_at": dynamics["converged_at"]})

        # -- Врезка D: методология точности (Фаза 2) -----------------------
        # Честный интервал уверенности вокруг реальной точки прогноза: ансамбль
        # по одобренным сценариям + бюджет ошибки + детектор режима + конформная
        # поправка по журналу прогноз↔факт (при пустом журнале — интервал
        # ансамбля, без схлопывания). Ленивый импорт: при выключенном флаге
        # пакет iki.accuracy не загружается, поток байт-в-байт прежний.
        accuracy_result = None
        if accuracy_on:
            from .accuracy import uncertainty as _acc
            from .decision.store import DecisionStore
            eq_meta = dynamics.get("equilibrium", {})
            regime_flag = eq_meta.get("equilibrium_type", "base")
            point = float(dynamics.get("final_yes", aggregates[0].yes_rate
                                       if aggregates else 0.0))
            approved = [d for d in scenario_drafts if d.approved]
            accuracy_result = _acc.assess(
                agents, base_scenario, product, income_ref_map,
                approved, intake.facts, intake.machine_input.numeric, point,
                store=DecisionStore(), geo=geo, product_ref=product_ref,
                decision_class=f"{product.family}:{verdict.deviation_class}:{regime_flag}")
            log("Ф2-точность: ансамбль + честный интервал",
                {"interval": accuracy_result["interval"],
                 "regime_shifted": accuracy_result["regime"]["shifted"],
                 "history_used": accuracy_result["history_used"]})

        # -- Модуль 13: сборка отчёта (выдача) -----------------------------
        now = time.time()
        report = Report(
            id=Report.new_id(),
            created_at=now,
            expires_at=now + config.REPORT_TTL_HOURS * 3600,
            geo=geo, tier=tier,
            decision_text=decision_text, product_ref=product_ref,
            recommendation=doc["recommendation"], summary=doc["summary"],
            verdict=verdict, iterations=iterations, sample_size=len(agents),
            aggregates=aggregates, hypotheses=hypotheses,
            external_contour=external, agent_frames=agent_frames,
            survey_protocol=survey_protocol, map_agents=map_agents,
            calibration=calibration, dynamics=dynamics,
        )

        # честный интервал уверенности → поля отчёта (surface-ится в JSON)
        if accuracy_result is not None:
            report.accuracy = accuracy_result
            report.calibrated_confidence = accuracy_result["interval"]

        # -- Врезка F: рассуждающий слой «Мозг» (за флагом IKI_BRAIN) -------
        # Read-only оркестрация L0–L3 над сценарием → аннотация Report.brain.
        # Ленивый импорт: при выключенном флаге пакет iki.brain не загружается,
        # поле brain пусто и в to_dict не surface-ится → выдача байт-в-байт.
        # «Мозг» никогда не роняет основной поток (страховка на исключение).
        if bool(brain):
            try:
                from .brain import build_brain_report
                report.brain = build_brain_report(
                    agents, base_scenario, product, income_ref_map,
                    geo=geo, product_ref=product_ref,
                    decision_text=decision_text)
            except Exception:
                report.brain = {}

        # -- Врезка E: режим Decision Intelligence (Фаза 0) ----------------
        # Записываем прогноз в неэфемерный леджер и собираем объект Decision —
        # обёртку над Report. Ленивый импорт: при выключенном флаге слой
        # iki.decision даже не загружается, поток остаётся прежним.
        if decision_mode:
            self._record_decision(report, geo, product_ref, decision_text,
                                  product, base_scenario, verdict, seed or 0,
                                  calibration, dynamics, learned_priors,
                                  agents, income_ref_map,
                                  intake.machine_input.numeric, causal=causal)
        return report

    def _record_decision(self, report: Report, geo: str, product_ref: str,
                         decision_text: str, product, base_scenario,
                         verdict, seed: int, calibration: Dict[str, Any],
                         dynamics: Dict[str, Any], learned_priors=None,
                         agents=None, income_ref_map=None,
                         machine_numeric=None, causal: Optional[bool] = None) -> None:
        """Фаза 0: снимок прогноза → леджер, сборка Decision-обёртки над Report.

        Значения реактивности/интервалов здесь базовые (равны точечным) —
        реактивная динамика их наполнит в Фазе 1, честные интервалы в Фазе 2.
        Схема леджера стабильна с самого начала, чтобы ранние прогнозы
        оставались сопоставимы с будущими фактами."""
        import hashlib
        from .decision.model import (Decision, ForecastRecord, Option,
                                      OutcomeForecast, Recommendation,
                                      scenario_hash)
        from .decision.store import DecisionStore

        store = DecisionStore()
        base_yes = report.aggregates[0].yes_rate if report.aggregates else 0.0
        avg_conf = report.aggregates[0].avg_confidence if report.aggregates else 0.0
        final_yes = float(dynamics.get("final_yes", base_yes))
        peak_yes = float(dynamics.get("peak_yes", final_yes))
        # static — тот же срез выборки, что и equilibrium (для честной разности,
        # измеряющей реактивность): при реактивной динамике это одношаговый
        # прогноз, при обычной — начальная доля диффузии.
        static_yes = float(dynamics.get("initial_yes", base_yes))
        eq_meta = dynamics.get("equilibrium", {})
        regime_flag = eq_meta.get("equilibrium_type", "base")

        meta = (self.library.meta(geo) or {})
        pop_version = f"{geo.upper()}#{meta.get('seed', seed)}:{meta.get('count', report.sample_size)}"
        calib_version = "c_" + hashlib.md5(
            repr(sorted(calibration.items())).encode("utf-8")).hexdigest()[:10]
        scen_params = {"price_change": getattr(base_scenario, "price_change", 0.0),
                       "features": getattr(base_scenario, "features", {})}
        sh = scenario_hash(geo, product_ref, decision_text, scen_params)

        # разброс/бюджет/провенанс — из результата методологии точности (Ф2),
        # если она считалась (иначе базовые значения)
        acc = report.accuracy or {}
        ens_spread = float((acc.get("ensemble") or {}).get("spread", 0.0))
        budget = acc.get("error_budget") or {}
        rel = acc.get("reliability") or {}
        acc_regime = acc.get("regime") or {}

        # -- Фаза 5: рут-векторы для причинного слоя (только под флагом) ----
        # причинный слой: per-request (через параметр) либо из окружения при None
        causal_on = config.causal_default() if causal is None else bool(causal)
        causal_fields: Dict[str, Any] = {}
        if causal_on and agents is not None:
            causal_fields = self._causal_record_fields(
                agents, base_scenario, product, income_ref_map,
                machine_numeric or {}, eq_meta)

        # тот же half_width, что даёт интервал OutcomeForecast (build.py) —
        # используем его и для леджера, чтобы accuracy_summary().coverage
        # сверял факт с РЕАЛЬНО тем интервалом, что показывался пользователю.
        # Без калибровки (Фаза 0/accuracy выкл) half_width=0 → вырожденный
        # интервал (low==high==final_yes) — честно означает «не считался».
        half_width0 = float((report.calibrated_confidence or {}).get("half_width", 0.0))

        forecast = ForecastRecord(
            geo=geo, product_ref=product_ref, family=product.family,
            scenario_hash=sh,
            decision_class=f"{product.family}:{verdict.deviation_class}:{regime_flag}",
            base_yes_rate=round(base_yes, 6),
            equilibrium_yes_rate=round(final_yes, 6),
            static_yes_rate=round(static_yes, 6),
            interval_low=round(max(0.0, final_yes - half_width0), 6),
            interval_high=round(min(1.0, final_yes + half_width0), 6),
            sample_scope="full", peak_demand=round(peak_yes, 6),
            avg_confidence=round(avg_conf, 6), ensemble_spread=round(ens_spread, 6),
            sigma2_scenario=budget.get("sigma2_scenario", 0.0),
            sigma2_param=budget.get("sigma2_param", 0.0),
            sigma2_pop=budget.get("sigma2_pop", 0.0),
            low_provenance=bool(rel.get("low_provenance", False)),
            top_sources=list(rel.get("top_sources", [])),
            regime_shifted=bool(eq_meta.get("regime_star", "normal") != "normal"
                                or acc_regime.get("shifted", False)),
            prices_star=list(eq_meta.get("prices_star", [])),
            sentiment_star=float(eq_meta.get("sentiment_star", 0.0)),
            trust_star=float(eq_meta.get("trust_star", 0.0)),
            converged_at=int(dynamics.get("converged_at", 0)),
            calib_version=calib_version, population_version=pop_version,
            prior_version=(learned_priors.model_version if learned_priors
                           else "neutral"),
            seed=seed, sample_size=report.sample_size,
            **causal_fields,
        )
        forecast_id = store.append_forecast(forecast)

        # -- Фаза 4: богатый объект Decision — опции, рекомендация, мониторинг
        from .decision.build import (build_options, build_forecasts,
                                     rank_and_recommend, build_monitoring)
        half_width = float((report.calibrated_confidence or {}).get("half_width", 0.0))
        regime_shifted = bool((report.accuracy or {}).get("regime", {}).get("shifted")
                              or eq_meta.get("regime_star", "normal") != "normal")
        if agents is not None:
            options = build_options(base_scenario, decision_text, geo, product_ref)
            forecasts = build_forecasts(agents, base_scenario, product,
                                        income_ref_map, options, half_width)
            recommendation = rank_and_recommend(options, forecasts, avg_conf)
        else:                              # без выборки — минимальная опция
            options = [Option(key="base", label="Базовое решение", scenario_ref=sh)]
            forecasts = [OutcomeForecast(option_key="base", yes_rate=round(final_yes, 6),
                         equilibrium_yes_rate=round(final_yes, 6),
                         static_yes_rate=round(static_yes, 6))]
            recommendation = Recommendation(chosen_option="base",
                                            confidence=round(avg_conf, 6),
                                            ranking=["base"], note=report.recommendation)
        monitoring = build_monitoring(machine_numeric or {}, regime_shifted)

        decision = Decision(
            id=Decision.new_id(), created_at=report.created_at, geo=geo,
            product_ref=product_ref, decision_text=decision_text, seed=seed,
            population_version=pop_version,
            prior_version=(learned_priors.model_version if learned_priors
                           else "neutral"),
            options=options, forecasts=forecasts, recommendation=recommendation,
            monitoring=monitoring, report_ref=report.id, forecast_id=forecast_id,
        )
        decision_id = store.append_decision(decision)

        # surface-инг в Report (ключи попадут в JSON через Report.to_dict)
        report.decision_id = decision_id
        report.forecast_id = forecast_id
        report.options_forecast = [f.to_dict() for f in forecasts]
        # интервал: если методология точности (Ф2) уже посчитала честный —
        # не затираем; иначе — точечная заглушка Фазы 0 в ТОЙ ЖЕ схеме ключей.
        if not report.calibrated_confidence:
            report.calibrated_confidence = {
                "point": round(final_yes, 6),
                "low": round(final_yes, 6),
                "high": round(final_yes, 6),
                "half_width": 0.0,
                "method": "none(phase0)",
            }
        report.monitoring = monitoring.to_dict()

    def _causal_record_fields(self, agents, base_scenario, product,
                             income_ref_map, machine_numeric: Dict[str, Any],
                             eq_meta: Dict[str, Any]) -> Dict[str, Any]:
        """Рут-вектор + модельные каналы + коэффициенты для причинного слоя (Ф5).

        Записывается в леджер только под флагом IKI_CAUSAL; это топливо для
        атрибуции (``iki explain``) и discovery (``iki discover``).
        """
        import numpy as np
        from .engine.vector import build_arrays, _components
        prices_star = eq_meta.get("prices_star", []) or []
        root_vector = {
            "central_bank.inflation_rate":
                float(machine_numeric.get("central_bank.inflation_rate", 0.0)),
            "central_bank.policy_rate":
                float(machine_numeric.get("central_bank.policy_rate", 0.0)),
            "price_change": float(getattr(base_scenario, "price_change", 0.0) or 0.0),
            "market.competitor_rate_rel":
                float(prices_star[1]) if len(prices_star) > 1 else 1.0,
            "media.sentiment": float(eq_meta.get("sentiment_star", 0.0)),
            "market.trust": float(eq_meta.get("trust_star", 0.5)),
        }
        p_dict = product.to_engine_dict()
        cap = min(len(agents), 20000)
        A = build_arrays(agents[:cap], p_dict, income_ref_map)
        comps = _components(A, base_scenario.to_engine_dict(), p_dict)
        keys = ["price", "income", "risk", "afford", "demo", "comply", "feat"]
        model_channels = {k: round(float(np.mean(comps[i])), 6)
                          for i, k in enumerate(keys)}
        levers = base_scenario.to_engine_dict()
        return {
            "root_vector": {k: round(v, 6) for k, v in root_vector.items()},
            "model_channels": model_channels,
            "scenario_levers": {k: (round(v, 6) if isinstance(v, (int, float))
                                    else v) for k, v in levers.items()},
            "calibrated_coeffs": {k: round(p_dict[k], 6)
                                  for k in ("a0", "kappa_p", "kappa_r", "eps_base")},
        }


def _pick_sample_indices(n: int, seed: Optional[int]) -> List[int]:
    """Сколько и какие агенты попадают в граф процесса (ТЗ 9,
    config.GRAPH_SAMPLE_MIN/MAX/SCALE) — количество растёт с размером
    выборки отчёта, так что крупные тарифы выглядят заметно плотнее.
    """
    target = int(config.GRAPH_SAMPLE_SCALE * math.sqrt(max(n, 1)))
    cap = max(config.GRAPH_SAMPLE_MIN, min(target, config.GRAPH_SAMPLE_MAX, n))
    rng = random.Random(seed if seed is not None else 0)
    return rng.sample(range(n), cap) if cap < n else list(range(n))


def _hypotheses_from_drafts(drafts) -> List[Hypothesis]:
    """Гипотезы отчёта из сценариев Алгоритма 9 (данные сети, база А4).

    Одобренные Алгоритмом 10 идут первыми. Если одобренных меньше нормы
    (config.SCENARIOS_MIN), список честно дополняется отклонёнными с явной
    пометкой — система никогда не отвечает «данных нет».
    """
    approved = [d for d in drafts if d.approved]
    rest = [d for d in drafts if not d.approved]
    chosen = approved + rest[:max(config.SCENARIOS_MIN - len(approved), 0)]
    out: List[Hypothesis] = []
    for d in chosen:
        # Формулировка = короткое человеческое условие сценария; результат
        # (доля «да», сдвиг, вердикт) показывается отдельными колонками,
        # поэтому в текст его дублировать не нужно. Обоснование и источник
        # уходят в rationale (видно в .docx и в подсказке).
        mark = "" if d.approved else " · справочно"
        out.append(Hypothesis(
            statement=_capitalize(d.scenario.description) + mark,
            scenario=d.scenario,
            rationale=d.rationale + " Источник (база А4): "
                      + ", ".join(d.based_on[:3]),
        ))
    return out


def _frame_from_decisions(profiles: list, decisions: list, label: str) -> Dict[str, Any]:
    """Один кадр анимации графа: профиль + решение той же подвыборки агентов
    под одним конкретным сценарием (базовый / «а если» / гипотеза)."""
    out = []
    for a, d in zip(profiles, decisions):
        out.append({
            "term": d.key_term or "base", "dec": d.decision,
            "conf": d.confidence, "factor": d.key_factor,
            "V": d.V, "contrib": d.contrib,
            "age": a.age, "income": a.income, "region": a.region,
            "married": a.married, "children": a.children,
            "religion": a.religion, "profession": a.profession,
            "business_owner": a.business_owner, "observance": a.observance,
        })
    return {"label": label, "agents": out}


def _frame_sig(frame: Dict[str, Any]) -> tuple:
    """Визуальная сигнатура кадра (решение + причина по каждому агенту) —
    два кадра с одинаковой сигнатурой на графе неотличимы."""
    return tuple((a["dec"], a["term"]) for a in frame["agents"])


def _trim(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def _capitalize(s: str) -> str:
    s = (s or "").strip()
    return (s[0].upper() + s[1:]) if s else s


def _placeholder_scenario(product_ref: str):
    """Лёгкий сценарий-заглушка для отчёта Алгоритма 1 (до Функции 3)."""
    from .engine.products import get_product
    from .models import Scenario
    p = get_product(product_ref)
    return Scenario(product=p.family, product_ref=product_ref,
                    description="распределение вводных")


def run_analysis(geo: str, tier: str, product_ref: str, decision_text: str,
                 user_inputs: Optional[Dict[str, Any]] = None, **kwargs) -> Report:
    """Удобная обёртка: собрать пайплайн и выполнить один цикл."""
    return Pipeline().run(geo, tier, product_ref, decision_text, user_inputs, **kwargs)
