"""Командный интерфейс Iki.

Подкоманды:
  analyze              — прогнать полный цикл анализа и выдать .docx + .html
  intake               — прогнать только цепочку приёма (Модуль 1, А1–А7)
  generate-population  — сгенерировать и сохранить популяцию по географии
  purge                — физически удалить просроченные отчёты (>48ч)
  serve                — запустить HTTP API + веб-UI
  osint                — entity-targeted OSINT-разведка под мандатом (за IKI_OSINT)
  tiers / products / geos — справочная информация
"""

from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from . import config
from .accounts import GeoBlockedError
from .analyst.factory import get_analyst
from .engine.products import list_products
from .geo import BLOCKED_COUNTRIES, SUPPORTED_COUNTRIES, UnknownGeographyError
from .lifecycle import ReportStore
from .pipeline import Pipeline
from .population.library import PopulationLibrary
from .tariffs import list_tiers


def _cmd_analyze(args: argparse.Namespace) -> int:
    user_inputs = {}
    if args.income:
        user_inputs["income"] = args.income
    if args.price:
        user_inputs["price"] = args.price
    trace: List[dict] = []
    analyst = get_analyst(args.analyst)
    try:
        report = Pipeline(analyst=analyst).run(
            geo=args.geo, tier=args.tier, product_ref=args.product,
            decision_text=args.decision, user_inputs=user_inputs,
            sample_size=args.sample_size, seed=args.seed, trace=trace,
        )
    except (GeoBlockedError, UnknownGeographyError, KeyError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 2

    store = ReportStore(root=args.out) if args.out else ReportStore()
    store.render(report, trace)

    print(f"\n=== Отчёт {report.id} ===")
    print(f"Аналитик: {analyst.name} | Тариф: {report.tier} | "
          f"Выборка: {report.sample_size} | Итераций: {report.iterations}")
    print(f"\n{report.recommendation}\n")
    print(report.summary)
    print(f"\nВердикт КК: {'пройден' if report.verdict.passed else 'с замечаниями'} "
          f"(отклонение {report.verdict.deviation:.0%}, "
          f"класс «{report.verdict.deviation_class}»)")
    if report.hypotheses:
        print("\nГипотезы:")
        for h in report.hypotheses:
            mark = "✓" if h.supported else "✗"
            print(f"  {mark} {h.statement}  [{(h.effect or 0):+.0%}]")
    print(f"\nФайлы:\n  docx: {report.docx_path}\n  html: {report.html_path}")
    return 0


def _cmd_intake(args: argparse.Namespace) -> int:
    from .intake.chain import IntakeChain

    user_inputs = {}
    if args.income:
        user_inputs["income"] = args.income
    if args.price:
        user_inputs["price"] = args.price
    try:
        result = IntakeChain().run(
            geo=args.geo, decision_text=args.decision, user_inputs=user_inputs,
        )
    except (GeoBlockedError, UnknownGeographyError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 2

    q = result.query
    print("=== Цепочка приёма (Модуль 1, интейк-Алгоритмы 1–7) ===\n")
    print(f"А1 — разбор запроса: предложений {len(q.sentences)}, "
          f"слов {sum(len(w) for w in q.words)}")
    print(f"     намерение: {q.intent} | объект: {q.object_hint or '—'} | "
          f"величина: {q.magnitude_pct:.0%} | продукт: {q.product_hint or '—'}")
    print(f"\nА2/А3 — постановка: {result.task.goal}")
    if result.task.missing_user:
        print(f"     пробелы отчётности (только от пользователя): "
              f"{', '.join(result.task.missing_user)}")
    print(f"     требований внешнего контура: {len(result.task.need)}")

    print(f"\nА4/А5 — раундов поиска: {result.search_rounds}, "
          f"достоверных фактов: {len(result.facts)}, "
          f"отбраковано: {len(result.rejected)}")
    for f in result.facts:
        val = f"{f.value} {f.unit}".strip() if not isinstance(f.value, str) \
            else (f.value[:70] + "..." if len(str(f.value)) > 70 else f.value)
        print(f"     [OK] {f.key}: {val}  [{f.source_name}, {f.published}]")
    for f in result.rejected:
        print(f"     [X]  {f.key}  [{f.source_name}] — {'; '.join(f.notes[-1:])}")
    if result.banned_sources:
        print(f"     источники под баном: {', '.join(result.banned_sources)}")

    mats = result.materials
    by_type = {}
    for m in mats:
        by_type[m.doc_type] = by_type.get(m.doc_type, 0) + 1
    print(f"\nА4-база: {len(mats)} материалов из "
          f"{len({m.source for m in mats})} источников, "
          f"~{round(sum(m.size_mb for m in mats), 1)} МБ "
          f"({', '.join(f'{k}: {v}' for k, v in sorted(by_type.items()))})")
    print(f"     хранилище сервера: {result.library_path}")

    s = result.sufficiency
    print(f"\nА6 — достаточность: {'ДА' if s.sufficient else 'НЕТ'}")
    if s.still_missing:
        print(f"     не закрыто: {', '.join(s.still_missing)}")

    m = result.machine_input
    print(f"\nА7 — машинный массив: {len(m.numeric)} чисел, {len(m.text)} текстов")
    for k, v in m.numeric_array:
        print(f"     {k} = {v}")
    return 0


def _cmd_prepare(args: argparse.Namespace) -> int:
    from .intake.preparation import run_preparation

    user_inputs = {}
    if args.income:
        user_inputs["income"] = args.income
    if args.price:
        user_inputs["price"] = args.price
    try:
        r = run_preparation(
            geo=args.geo, decision_text=args.decision, user_inputs=user_inputs,
            tier=args.tier, n_agents=args.agents, seed=args.seed,
        )
    except (GeoBlockedError, UnknownGeographyError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 2

    it = r.intake
    print("=== Подготовка (интейк-Алгоритмы 1–10) ===\n")
    print(f"А1–А3: {it.task.goal}")
    print(f"А4–А6: фактов {len(it.facts)}, база {len(it.materials)} "
          f"материалов (~{round(sum(m.size_mb for m in it.materials), 1)} МБ), "
          f"достаточность: {'ДА' if it.sufficiency.sufficient else 'НЕТ'}")
    print(f"А7: {len(it.machine_input.numeric)} чисел, "
          f"{len(it.machine_input.text)} текстов")

    print(f"\nА8 — принципы разделения характеристик "
          f"({len(r.principles.rules)} правил):")
    for rule in r.principles.rules:
        print(f"     • {rule.trait}: {rule.principle}")

    print(f"\nА9 — агентов создано: {len(r.agents)}, "
          f"сценариев: {len(r.scenarios)}")
    print(f"\nА10 — агенты: "
          f"{'реалистичны' if r.realism.agents_ok else 'есть замечания'}; "
          f"сценарии: одобрено {r.realism.approved_scenarios}, "
          f"отклонено {r.realism.rejected_scenarios}")
    for d in r.scenarios[:12]:
        mark = "[OK]" if d.approved else "[X] "
        print(f"     {mark} {d.scenario.description}"
              f"  <- {', '.join(d.based_on)}")
    if len(r.scenarios) > 12:
        print(f"     ... и ещё {len(r.scenarios) - 12} сценариев")
    return 0


def _cmd_survey(args: argparse.Namespace) -> int:
    from .analyst.offline import parse_decision
    from .engine.products import get_product
    from .engine.survey import run_survey
    from .geo import get_geography
    from .population.library import PopulationLibrary

    try:
        geo_profile = get_geography(args.geo)
        agents = PopulationLibrary().get(args.geo, args.sample_size, args.seed)
    except (GeoBlockedError, UnknownGeographyError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 2
    income_ref = {r: info[1] for r, info in geo_profile.regions.items()}
    scen = parse_decision(args.decision, args.product, {})
    product = get_product(args.product)

    r = run_survey(agents, scen, product, income_ref, seed=args.seed or 0,
                   rounds=args.rounds)

    print("=== Опрос внутри Чёрного ящика №1 ===\n")
    print(f"Вопрос агентам: {r.question}")
    ns = r.network_stats
    print(f"\nСеть связей: рабочих {ns.get('work_ties', 0)}, "
          f"окружение {ns.get('community_ties', 0)}, "
          f"соцсети {ns.get('online_ties', 0)} "
          f"(средняя степень {ns.get('degree_avg', 0)})")
    print("\nХод опроса (волны влияния):")
    for w in r.waves:
        label = "личные ответы" if w.round == 0 else f"волна {w.round}"
        extra = "" if w.round == 0 else (
            f" | передумало {w.flipped} "
            f"(в «да» {w.flipped_to_yes}, в «нет» {w.flipped_to_no})")
        print(f"  {label:14} доля «да» = {w.yes_rate:.1%}{extra}")
    print(f"\nИтог: «да» {r.yes_rate:.1%}, всего передумало под влиянием "
          f"окружения: {r.flipped_total}")

    print("\nПричины ответов (топ):")
    for reason, cnt in list(r.reason_counts.items())[:8]:
        print(f"  {cnt:>7} × {reason}")

    print("\nПротокол (выборка агентов):")
    for rec in r.records_sample:
        p = rec.profile
        mind = (f" [передумал, был «{rec.initial_answer}»]"
                if rec.changed_mind else "")
        print(f"  Агент #{rec.agent_index}: {p['age']} лет, {p['region']}, "
              f"{p['profession']}, доход {p['income']:,}")
        print(f"    Ответ: «{rec.answer.upper()}» "
              f"(уверенность {rec.confidence:.0%}){mind}")
        print(f"    Почему: {rec.reason}")
    return 0


def _cmd_generate_population(args: argparse.Namespace) -> int:
    lib = PopulationLibrary()
    try:
        n = lib.generate(args.geo, args.size, args.seed)
    except (GeoBlockedError, UnknownGeographyError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 2
    meta = lib.meta(args.geo)
    print(f"Сгенерировано {n} агентов для {args.geo}.")
    print(f"Хранилище: {lib._data_path(args.geo)}")
    if meta:
        m = meta["marginals"]
        print(f"Средний доход: {m['avg_income']}, "
              f"доля мусульман: {m['religion_share'].get('muslim', 0):.2f}")
    return 0


def _cmd_purge(args: argparse.Namespace) -> int:
    store = ReportStore()
    purged = store.purge_expired()
    print(f"Физически удалено просроченных отчётов: {len(purged)}")
    for pid in purged:
        print(f"  - {pid}")
    print(f"Популяции не затронуты (постоянное хранение, ТЗ 8): "
          f"{PopulationLibrary().root}")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    from .api.server import serve
    serve(host=args.host, port=args.port)
    return 0


def _cmd_tiers(_args: argparse.Namespace) -> int:
    print("Тарифы (ТЗ 7.1):")
    for t in list_tiers():
        topup = "нет" if t["topup_standard_usd"] is None else f"${t['topup_standard_usd']}"
        print(f"  {t['key']:<11} {t['label']:<14} агентов={t['agents']:>7} "
              f"${t['price_month_usd']:>7}/мес отчётов={t['reports_included']} "
              f"докуп={topup} функции={t['enabled_functions']}")
    return 0


def _cmd_products(_args: argparse.Namespace) -> int:
    print("Продукты (engine-spec 4):")
    for p in list_products():
        print(f"  {p['key']:<18} [{p['family']:<9}] {p['label']}")
    return 0


def _cmd_geos(_args: argparse.Namespace) -> int:
    print("Поддерживаемые страны (ТЗ 1.2/10.3):")
    for c, n in SUPPORTED_COUNTRIES.items():
        print(f"  {c} — {n}")
    print("\nЗаблокированные страны (ТЗ 10.3, вне списка Anthropic):")
    for c, n in BLOCKED_COUNTRIES.items():
        print(f"  {c} — {n}")
    return 0


def _cmd_train(args: argparse.Namespace) -> int:
    """Офлайн-тренер (Фаза 3): обучить приоры на исходах и опубликовать версию."""
    import time
    from .decision.recalibrate import train
    p = train(args.geo, args.product, now=time.time())
    if p.is_neutral:
        print(f"Недостаточно закрытых исходов для {args.geo}/{args.product} — "
              f"приоры остаются нейтральными (обучение не публиковалось).")
        return 0
    print(f"Опубликована версия приоров: {p.model_version}")
    print(f"  обучено на {p.n_reconciled} исходах, доверие λ={p.lambda_used}")
    print(f"  поправка базовой склонности: {p.base_shift:+.4f}")
    print(f"  дрейф режима: {p.drift.get('drift')} ({p.drift.get('note', '')})")
    return 0


def _cmd_monitor(args: argparse.Namespace) -> int:
    """Мониторинг последствий решения (Фаза 4): свежий снимок против порогов."""
    from .decision.store import DecisionStore
    from .decision.monitor import check_monitoring
    dec = DecisionStore().find_decision(args.geo, args.decision)
    if dec is None:
        print(f"Решение {args.decision} не найдено для {args.geo}.")
        return 1
    current: dict = {}
    if args.inflation is not None:
        current["central_bank.inflation_rate"] = args.inflation
    if args.rate is not None:
        current["central_bank.policy_rate"] = args.rate
    res = check_monitoring(dec, current)
    icon = {"ok": "OK", "watch": "ВНИМАНИЕ", "breach": "НАРУШЕНИЕ"}
    print(f"Мониторинг решения {args.decision}: {icon.get(res['status'], res['status'])}")
    for t in res["triggers"]:
        print(f"  {t['metric']}: {icon.get(t['status'], t['status'])} "
              f"(порог {t['threshold']}, текущее {t.get('current', 'н/д')})")
    if res["status"] == "breach":
        print("  → рекомендуется пересчёт решения.")
    return 0


def _cmd_explain(args: argparse.Namespace) -> int:
    """Причинная атрибуция прогноза (Фаза 5): φ по рутам + каналы + контрфактика."""
    from .decision.store import DecisionStore
    from .population.library import PopulationLibrary
    from .engine.products import get_product
    from .models import Scenario
    from .geo import get_geography
    from .causal.attribution import attribute
    fc = DecisionStore().find_forecast(args.geo, args.prediction_id)
    if fc is None:
        print(f"Прогноз {args.prediction_id} не найден для {args.geo}.")
        return 1
    rv = fc.root_vector
    if not rv:
        print("У прогноза нет рут-вектора (сделан без IKI_CAUSAL). "
              "Перезапустите анализ с IKI_CAUSAL=1.")
        return 1
    product = get_product(fc.product_ref)
    lv = fc.scenario_levers or {}
    scen = Scenario(product=product.family, product_ref=fc.product_ref,
                    price_change=lv.get("price_change", 0.0),
                    price=lv.get("price", 0.0), payment=lv.get("payment", 0.0),
                    substitutes=lv.get("substitutes", 1.0),
                    features=lv.get("features", {}) or {})
    geo_p = get_geography(args.geo)
    irm = {r: info[1] for r, info in geo_p.regions.items()}
    agents = PopulationLibrary().get(args.geo, min(fc.sample_size or 40000, 20000), None)
    res = attribute(agents, scen, product, rv, irm)
    print(f"Причинная атрибуция прогноза {args.prediction_id}:")
    print(f"  Δ доли «да»: {res.total_effect:+.1%} "
          f"(baseline {res.baseline_yes:.1%} → факт {res.factual_yes:.1%})")
    for root, phi in sorted(res.phi.items(), key=lambda kv: -abs(kv[1])):
        flag = " · неотличимо от нуля" if root in res.indistinguishable else ""
        print(f"    {root}: {phi:+.1%} [{res.phi_kind.get(root)}]{flag}")
    ch = {k: round(v, 3) for k, v in res.channel_route.items() if abs(v) > 0.001}
    print(f"  каналы: {ch}")
    print(f"  SE(эффекта)={res.se_delta:.3f}; efficiency gap={res.efficiency_gap:.1e}")
    print(f"  {res.note}")
    return 0


def _cmd_discover(args: argparse.Namespace) -> int:
    """Causal discovery (Фаза 5): кандидаты недостающих причинных рёбер из исходов."""
    import time
    from .causal.discovery import discover, CandidateStore
    rep = discover(args.geo, args.product, now=time.time(),
                   candidate_store=CandidateStore())
    print(f"Causal discovery {args.geo}/{args.product}: {rep.status}, "
          f"пар прогноз↔факт: {rep.n_pairs}")
    if rep.status != "ok":
        print("  Недостаточно данных — нужно больше закрытых исходов (POST /api/outcome).")
        return 0
    print(f"  ожидаемое число ложных рёбер (BH-FDR): {rep.expected_false_edges:.2f}")
    if not rep.candidate_edges:
        print("  Кандидатов недостающих рёбер не найдено — теория адекватна данным.")
    for e in rep.candidate_edges:
        endo = " [эндогенный — не причинный]" if e.endogenous else ""
        print(f"    {e.root_key}: {e.kind}, связь={e.residual_assoc:+.3f}, "
              f"q={e.q_value:.3f}, robustness={e.robustness_value:.3f}{endo}")
        print(f"        {e.note}")
    print("  Допущения (честность вывода):")
    for a in rep.assumptions:
        print(f"    - {a}")
    return 0


def _cmd_backtest(args: argparse.Namespace) -> int:
    """Доказательный бэктест точности: точность+интервал, обучение, discovery."""
    import json as _json
    from pathlib import Path
    from .validation.backtest import (run_backtest, backtest_accuracy,
                                       backfill_ledger, proof_html, score_real)
    rep = run_backtest(seed=args.seed, n_markets=args.markets)
    a, l, d = rep.accuracy, rep.learning, rep.discovery
    print("Доказательный бэктест Iki (seed=%d):" % args.seed)
    print("  1) Точность: средняя ошибка статик→реактив %.1f%% -> %.1f%%; "
          "смещение %+.3f -> %+.3f; покрытие %.0f%% (цель %.0f%%)"
          % (100 * a["mae_static"], 100 * a["mae_reactive"], a["bias_static"],
             a["bias_reactive"], 100 * a["empirical_coverage"],
             100 * a["target_coverage"]))
    print("  2) Обучение: MAE %.1f%% -> %.1f%% (снижение %.1f%%) на %d отложенных, "
          "base_shift %+.4f" % (100 * l["mae_cold"], 100 * l["mae_warm"],
                                l["gain_pct"], l["n_test"], l["base_shift"]))
    print("  3) Причинность: подброшена %s -> recall %.0f, precision %.0f, ложных %d"
          % (d["injected_root"], d["recall"], d["precision"],
             len(d["false_positives"])))
    real = None
    if getattr(args, "from_json", None):
        try:
            pairs = _json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print("  [X] не удалось прочитать %s: %s" % (args.from_json, e))
            return 1
        if not isinstance(pairs, list) or not pairs:
            print("  [X] ожидался непустой JSON-массив пар «решение→факт».")
            return 1
        real = score_real(pairs, geo=args.geo)
        if real.get("n"):
            print("  4) РЕАЛЬНЫЕ ДАННЫЕ (%s, %d пар): средняя ошибка %.1f%%; "
                  "смещение %+.3f; покрытие %.0f%% (цель %.0f%%)"
                  % (args.geo, real["n"], 100 * real["mae"], real["bias"],
                     100 * real["coverage"], 100 * real["target_coverage"]))
    if args.backfill:
        acc = backtest_accuracy(seed=args.seed, n_markets=args.markets)
        n = backfill_ledger(acc, geo="UZ")
        print("  Бэкфилл: записано %d пар прогноз↔факт (источник synthetic_backtest)." % n)
    if args.html:
        Path(args.html).write_text(proof_html(rep, real=real), encoding="utf-8")
        print("  HTML-доказательство: %s" % args.html)
    print("  Оговорка: %s" % rep.disclaimer)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="iki",
        description="Iki — платформа макроэкономического и рыночного анализа "
                    "через детерминированную симуляцию микроагентов.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("analyze", help="прогнать полный цикл анализа")
    a.add_argument("--geo", default="UZ", help="код страны (по умолчанию UZ)")
    a.add_argument("--tier", default="premium", help="тариф (free/basic/premium/tactical/strategic)")
    a.add_argument("--product", default="consumer_credit", help="ключ продукта")
    a.add_argument("--decision", required=True, help="бизнес-решение, напр. 'поднять цену на 10%'")
    a.add_argument("--income", type=int, default=0, help="доход пользователя (сум/мес)")
    a.add_argument("--price", type=float, default=0.0, help="опорная цена/чек")
    a.add_argument("--sample-size", type=int, default=None, help="переопределить размер выборки")
    a.add_argument("--seed", type=int, default=None, help="seed популяции")
    a.add_argument("--analyst", default=None, choices=["offline", "anthropic", "auto"],
                   help="реализация функций Claude")
    a.add_argument("--out", default=None, help="каталог для отчётов")
    a.set_defaults(func=_cmd_analyze)

    i = sub.add_parser("intake", help="прогнать цепочку приёма (Модуль 1, А1–А7)")
    i.add_argument("--geo", default="UZ", help="код страны (по умолчанию UZ)")
    i.add_argument("--decision", required=True, help="запрос пользователя")
    i.add_argument("--income", type=int, default=0, help="доход из отчётности")
    i.add_argument("--price", type=float, default=0.0, help="опорная цена/чек")
    i.set_defaults(func=_cmd_intake)

    pp = sub.add_parser("prepare",
                        help="полная подготовка: А1–А10 (данные, принципы, "
                             "агенты, сценарии, проверка реалистичности)")
    pp.add_argument("--geo", default="UZ", help="код страны (по умолчанию UZ)")
    pp.add_argument("--decision", required=True, help="запрос пользователя")
    pp.add_argument("--income", type=int, default=0, help="доход из отчётности")
    pp.add_argument("--price", type=float, default=0.0, help="опорная цена/чек")
    pp.add_argument("--tier", default=None,
                    help="тариф (число агентов); без тарифа — MVP 200 000")
    pp.add_argument("--agents", type=int, default=None,
                    help="переопределить число агентов")
    pp.add_argument("--seed", type=int, default=0, help="seed генерации")
    pp.set_defaults(func=_cmd_prepare)

    sv = sub.add_parser("survey",
                        help="опрос ЧЯ№1: вопрос, волны влияния, причины")
    sv.add_argument("--geo", default="UZ", help="код страны")
    sv.add_argument("--decision", required=True, help="бизнес-решение")
    sv.add_argument("--product", default="consumer_credit", help="ключ продукта")
    sv.add_argument("--sample-size", type=int, default=20000,
                    help="размер выборки агентов")
    sv.add_argument("--rounds", type=int, default=2, help="волн влияния")
    sv.add_argument("--seed", type=int, default=0, help="seed")
    sv.set_defaults(func=_cmd_survey)

    g = sub.add_parser("generate-population", help="сгенерировать и сохранить популяцию")
    g.add_argument("--geo", required=True, help="код страны")
    g.add_argument("--size", type=int, default=config.POPULATION_FLOOR, help="число агентов")
    g.add_argument("--seed", type=int, default=None, help="seed")
    g.set_defaults(func=_cmd_generate_population)

    pr = sub.add_parser("purge", help="физически удалить просроченные отчёты (>48ч)")
    pr.set_defaults(func=_cmd_purge)

    s = sub.add_parser("serve", help="запустить HTTP API + веб-UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(func=_cmd_serve)

    sub.add_parser("tiers", help="показать тарифы").set_defaults(func=_cmd_tiers)
    sub.add_parser("products", help="показать продукты").set_defaults(func=_cmd_products)
    sub.add_parser("geos", help="показать страны").set_defaults(func=_cmd_geos)

    tr = sub.add_parser("train",
                        help="обучить приоры на исходах и опубликовать версию (Фаза 3)")
    tr.add_argument("--geo", default="UZ", help="код страны")
    tr.add_argument("--product", default="consumer_credit", help="ключ продукта")
    tr.set_defaults(func=_cmd_train)

    mo = sub.add_parser("monitor",
                        help="проверить последствия решения против порогов (Фаза 4)")
    mo.add_argument("--geo", default="UZ", help="код страны")
    mo.add_argument("--decision", required=True, help="id решения (из леджера)")
    mo.add_argument("--inflation", type=float, default=None,
                    help="текущая инфляция (доля), если проверяем вручную")
    mo.add_argument("--rate", type=float, default=None,
                    help="текущая ставка ЦБ (доля)")
    mo.set_defaults(func=_cmd_monitor)

    ex = sub.add_parser("explain",
                        help="причинная атрибуция прогноза (Фаза 5)")
    ex.add_argument("--geo", default="UZ")
    ex.add_argument("--prediction-id", required=True, help="id прогноза из леджера")
    ex.set_defaults(func=_cmd_explain)

    ds = sub.add_parser("discover",
                        help="causal discovery: кандидаты недостающих рёбер из исходов (Фаза 5)")
    ds.add_argument("--geo", default="UZ")
    ds.add_argument("--product", default="consumer_credit")
    ds.set_defaults(func=_cmd_discover)

    bt = sub.add_parser("backtest",
                        help="доказательный бэктест точности (оффлайн, воспроизводимо)")
    bt.add_argument("--seed", type=int, default=0)
    bt.add_argument("--markets", type=int, default=12)
    bt.add_argument("--geo", default="UZ")
    bt.add_argument("--backfill", action="store_true",
                    help="записать пары прогноз↔факт в леджер (оживит вкладку «Точность»)")
    bt.add_argument("--from-json", default=None, dest="from_json",
                    help="путь к JSON-массиву РЕАЛЬНЫХ пар «решение→факт» "
                         "(раздел внешней валидности; шаблон real_pairs_template.json)")
    bt.add_argument("--html", default=None, help="сохранить HTML-доказательство по пути")
    bt.set_defaults(func=_cmd_backtest)

    # OSINT-разведка (за флагом IKI_OSINT; парсер не импортирует iki.osint)
    op = sub.add_parser(
        "osint", help="entity-targeted OSINT-разведка под мандатом (за IKI_OSINT)")
    op.set_defaults(func=lambda a: (op.print_help() or 0))
    opsub = op.add_subparsers(dest="osint_cmd")
    sc = opsub.add_parser("scan", help="разведать цель (домен/ip/email/…) под мандатом")
    sc.add_argument("--seed", required=True,
                    help="вид цели: domain|ip|email|username|org|person|netblock")
    sc.add_argument("--value", required=True, help="значение цели")
    sc.add_argument("--operator", required=True, help="идентификатор оператора")
    sc.add_argument("--mandate", required=True, help="правовое основание/ордер")
    sc.add_argument("--case", required=True, help="ссылка на дело")
    sc.add_argument("--depth", type=int, default=3, help="глубина каскада (по умолч. 3)")
    sc.set_defaults(func=_cmd_osint_scan)
    pv = opsub.add_parser("providers", help="каталог провайдеров (public/keyed)")
    pv.set_defaults(func=_cmd_osint_providers)

    # МЕТАТРОН — единый надзорный контур (за флагом IKI_METATRON)
    mt = sub.add_parser(
        "metatron", help="единый надзорный контур: переводы+связи+разведка+"
        "госзакупки под одним мандатом (за IKI_METATRON)")
    mt.set_defaults(func=lambda a: (mt.print_help() or 0))
    mtsub = mt.add_subparsers(dest="metatron_cmd")
    ms = mtsub.add_parser("status", help="из чего состоит контур: контуры + наблюдатели")
    ms.set_defaults(func=_cmd_metatron_status)
    md = mtsub.add_parser("demo", help="прогон на СИНТЕТИКЕ: переводы+связи под мандатом")
    md.add_argument("--operator", default="след-1", help="идентификатор оператора")
    md.add_argument("--mandate", default="ордер-демо", help="правовое основание/ордер")
    md.add_argument("--case", default="дело-демо", help="ссылка на дело")
    md.set_defaults(func=_cmd_metatron_demo)
    return p


def _metatron_disabled() -> bool:
    if not config.metatron_default():
        print("МЕТАТРОН выключен. Включите флаг:  IKI_METATRON=1\n"
              "(единый надзорный контур: переводы+связи+разведка+госзакупки под "
              "одним мандатом; см. iki/metatron/)")
        return True
    return False


def _cmd_metatron_status(_args: argparse.Namespace) -> int:
    """iki metatron status — из чего состоит контур (контуры + наблюдатели)."""
    if _metatron_disabled():
        return 0
    from .metatron import metatron_subsystems, watch_manifest
    print("МЕТАТРОН — писарь божий. Единый мандат, единый аудит.\n")
    print("ЗАПИСЫВАЕТ (лиды под мандатом):")
    labels = {"finint": "переводы — схемы дробления/дропов/отмыва",
              "linkgraph": "связи — плотные ячейки, гео-совпадения",
              "osint": "разведка — цель по открытым источникам",
              "integrity": "госзакупки — откаты, пустышки, инсайд, кумовство"}
    for s in metatron_subsystems():
        print(f"  • {s:10} {labels.get(s, '')}")
    print("\nВИДИТ (обезличенные источники в накопитель):")
    for w in watch_manifest():
        print(f"  • {w['title']:16} {w['privacy_line']}")
    print("\nРаскрытие личности — отдельно, в четыре глаза (reident).")
    return 0


def _cmd_metatron_demo(args: argparse.Namespace) -> int:
    """iki metatron demo — прогон на синтетике: переводы+связи под мандатом."""
    if _metatron_disabled():
        return 0
    from .metatron import MetatronContour
    from .finint import generate_network as fin_net
    from .linkgraph import generate_network as lg_net
    m = MetatronContour(operator=args.operator, mandate=args.mandate,
                        case_ref=args.case)
    g, _ = fin_net(seed=7, hard_negatives=True)
    lg, _ = lg_net()
    m.scan_transfers(g)
    m.scan_links(lg)
    s = m.summary()
    print(f"Дело {args.case} (оператор {args.operator}, мандат {args.mandate})")
    print(f"  поднято лидов: {s['total_leads']}  по контурам: {s['by_contour']}")
    print(f"  записей аудита: {s['audit_records']}")
    print("\n  топ-5 по вниманию (лиды, не приговоры):")
    for l in m.leads()[:5]:
        print(f"    [{l.contour}] {l.kind} · {l.subject} · severity={l.severity}")
    print(f"\n  {s['note']}")
    return 0


def _osint_disabled() -> bool:
    if not config.osint_default():
        print("OSINT-разведка выключена. Включите флаг:  IKI_OSINT=1\n"
              "(подсистема ведёт разведку по цели под мандатом; см. iki/osint/SPEC.md)")
        return True
    return False


def _cmd_osint_scan(args: argparse.Namespace) -> int:
    """iki osint scan — entity-targeted разведка под мандатом, с аудитом."""
    if _osint_disabled():
        return 2
    from .osint import ReconEngine
    from .osint.connectors import public_connectors, live_fetch_fn
    from .osint.materialize import graph_summary

    eng = ReconEngine(public_connectors())
    try:
        out = eng.scan(args.seed, args.value, operator=args.operator,
                       mandate=args.mandate, case_ref=args.case,
                       fetch_fn=live_fetch_fn(), max_depth=args.depth)
    except PermissionError as e:
        print("ОТКАЗАНО:", e)
        return 2
    if not out.get("ok", True):
        print("ошибка цели:", out.get("error"))
        return 1

    seed = out["seed"]
    print(f"скан {out['scan_id']}  цель {seed['kind']}:{seed['value']}")
    print(f"событий: {out['n_events']}   находок: {out['n_findings']}   "
          f"провайдеры: {', '.join(out['providers_used']) or '—'}")
    for p in out["prioritized_subjects"][:10]:
        print(f"  ВНИМАНИЕ {p['attention_score']:.2f}  {p['subject']}  "
              f"({', '.join(p['typologies'])})")
    g = graph_summary(out)
    print(f"граф связей: {g['n_nodes']} узлов, {g['n_edges']} рёбер  "
          f"[{', '.join(f'{k}:{v}' for k, v in g['nodes_by_type'].items())}]")
    print(out["disclaimer"])
    return 0


def _cmd_osint_providers(args: argparse.Namespace) -> int:
    """iki osint providers — каталог провайдеров (public/keyed, ToS)."""
    if _osint_disabled():
        return 2
    from .osint.connectors import public_specs
    for s in public_specs():
        print(f"  {s.key:<12} [{s.tier}]  {s.name}")
        print(f"      потребляет: {', '.join(s.consumes)}  →  порождает: "
              f"{', '.join(s.produces)}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
