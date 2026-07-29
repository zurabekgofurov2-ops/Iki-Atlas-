"""Доказательный бэктест точности платформы (оффлайн, детерминированно от seed).

Четыре проверки, каждая — воспроизводимый эксперимент, а не декларация:

1. ТОЧНОСТЬ (``backtest_accuracy``): на синтетических рынках с известной «истиной»
   (равновесие при СКРЫТЫХ от предсказателя параметрах реакции) сравнивает
   статичный и реактивный прогнозы; меряет MAPE, Brier, CRPS и — ключевое —
   ЭМПИРИЧЕСКОЕ ПОКРЫТИЕ честного интервала против целевого (интервал честен, если
   покрывает истину ≈ на заявленную долю).
2. ОБУЧЕНИЕ (``backtest_learning``): систематически смещённый предсказатель учится
   на первых K исходах (``train`` → base_shift) и меряется на ОТЛОЖЕННЫХ решениях —
   доказывает, что ошибка падает по мере накопления фактов.
3. ПРИЧИННОСТЬ (``backtest_discovery``): в «истину» подброшена ИЗВЕСТНАЯ скрытая
   причинная связь; проверяет, что discovery восстанавливает именно её (recall) и
   НЕ выдумывает ложных на шумовых рутах (precision, контроль FDR).
4. РЕАЛЬНЫЕ ДАННЫЕ (``score_real``): те же метрики на настоящих парах
   «решение→факт», когда они есть — честный мост к внешней валидности.

Честная оговорка (встроена в отчёт): проверки 1–3 доказывают ВНУТРЕННЮЮ валидность
на синтетической правде. Реальную рыночную точность подтверждают только реальные
исходы; ``score_real`` считает по ним те же метрики.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..accuracy import scoring
from ..accuracy.error_decomp import error_budget
from ..engine.calibration import calibrate_product
from ..engine.market_models import MarketConfig
from ..engine.products import get_product
from ..engine.reactive import firms_from_intake, simulate_reactive
from ..engine.social import build_graph
from ..engine.vector import _components, build_arrays
from ..geo import get_geography
from ..models import Scenario
from ..population.generator import generate_population

_ALPHA = 0.2                       # 1-alpha = целевое покрытие интервала (80%)
_DEF_AGENTS = 2500
_DEF_MARKETS = 12


# ==========================================================================
# Общий строитель синтетического «рынка» с известной истиной
# ==========================================================================
def _market(geo_p, product, irm, m: int, seed: int) -> Dict[str, Any]:
    """Один синтетический рынок: агенты, сценарий, макро и СКРЫТАЯ истина.

    Истина — равновесие при перебалансированном (скрытом) ``MarketConfig``;
    предсказатель его не знает и берёт дефолт. Детерминировано от (seed, m).
    """
    agents = generate_population(geo_p, _DEF_AGENTS, seed + m)
    graph = build_graph(agents, 0)
    dp = 0.03 + 0.01 * (m % 4)
    scen = Scenario(product=product.family, product_ref="consumer_credit",
                    description=f"рынок {m}", price_change=dp,
                    payment=1_200_000 + 100_000 * (m % 3), price=6_000_000)
    numeric = {"central_bank.inflation_rate": 0.08 + 0.01 * (m % 3),
               "central_bank.policy_rate": 0.12,
               "market.competitor_rate_rel": 1.0 + 0.03 * (m % 3)}

    # истина: равновесие при скрытых параметрах реакции
    true_cfg = MarketConfig(step=0.6, mu=0.20 + 0.05 * ((m % 3) - 1),
                            gamma=1.2 + 0.1 * (m % 2), kappa_sent=1.7)
    st, fm, rg = firms_from_intake(numeric, [], product, scen, true_cfg,
                                   reactive_on=True)
    truth = simulate_reactive(agents, scen, product, st, fm, rg, true_cfg,
                              irm, graph=graph, seed=0).equilibrium_demand
    return {"m": m, "agents": agents, "graph": graph, "scen": scen,
            "numeric": numeric, "truth": float(truth)}


def _macro_of(numeric: Dict[str, float]) -> Dict[str, float]:
    return {"central_bank.inflation_rate": numeric["central_bank.inflation_rate"],
            "central_bank.policy_rate": numeric["central_bank.policy_rate"]}


def _static_pred(mk: Dict[str, Any], product, irm, learned=None) -> float:
    """Одношаговый (статичный) прогноз доли «да» при данной калибровке."""
    prod_star, _ = calibrate_product(product, _macro_of(mk["numeric"]),
                                     learned=learned)
    A = build_arrays(mk["agents"], prod_star.to_engine_dict(), irm)
    V = _components(A, mk["scen"].to_engine_dict(),
                    prod_star.to_engine_dict())[-1]
    return float((V >= 0).mean())


def _reactive_pred(mk: Dict[str, Any], product, irm) -> float:
    """Прогноз платформы: реактивное равновесие с ДЕФОЛТНЫМ конфигом."""
    def_cfg = MarketConfig()
    st, fm, rg = firms_from_intake(mk["numeric"], [], product, mk["scen"],
                                   def_cfg, reactive_on=True)
    return float(simulate_reactive(mk["agents"], mk["scen"], product, st, fm, rg,
                                   def_cfg, irm, graph=mk["graph"],
                                   seed=0).equilibrium_demand)


# ==========================================================================
# 1. Точность + честность интервала
# ==========================================================================
def _mae(preds, actuals) -> float:
    return float(np.mean(np.abs(np.asarray(preds, float) - np.asarray(actuals, float))))


@dataclass
class AccuracyReport:
    n: int
    mae_static: float
    mae_reactive: float
    mape_static: float
    mape_reactive: float
    bias_static: float
    bias_reactive: float
    brier_reactive: float
    crps_reactive: float
    empirical_coverage: float
    target_coverage: float
    per_decision: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = {k: (round(v, 4) if isinstance(v, float) else v)
             for k, v in self.__dict__.items() if k != "per_decision"}
        d["verdict_bias"] = ("реактив снимает завышение статики"
                             if abs(self.bias_reactive) < abs(self.bias_static)
                             else "смещение не снято")
        d["verdict_coverage"] = ("интервал честен (покрытие ≈ цели)"
                                 if self.empirical_coverage + 1e-9 >=
                                 self.target_coverage - 0.15 else
                                 "интервал занижен")
        return d


def backtest_accuracy(seed: int = 0, n_markets: int = _DEF_MARKETS,
                      geo: str = "UZ", alpha: float = _ALPHA) -> AccuracyReport:
    geo_p = get_geography(geo)
    product = get_product("consumer_credit")
    irm = {r: info[1] for r, info in geo_p.regions.items()}
    z = NormalDist().inv_cdf(1.0 - alpha / 2.0)

    statics, reacts, truths, lows, highs, covered = [], [], [], [], [], []
    per: List[Dict[str, Any]] = []
    for m in range(n_markets):
        mk = _market(geo_p, product, irm, m, seed)
        sp = _static_pred(mk, product, irm)
        rp = _reactive_pred(mk, product, irm)
        tr = mk["truth"]
        budget = error_budget(mk["agents"], mk["scen"], product, irm,
                              ensemble_spread=0.0)
        hw = max(z * budget.sigma, 0.015)
        lo, hi = rp - hw, rp + hw
        inside = lo <= tr <= hi
        statics.append(sp); reacts.append(rp); truths.append(tr)
        lows.append(lo); highs.append(hi); covered.append(1.0 if inside else 0.0)
        per.append({"market": m, "static": round(sp, 4), "reactive": round(rp, 4),
                    "truth": round(tr, 4), "low": round(lo, 4), "high": round(hi, 4),
                    "in_interval": bool(inside),
                    "numeric": mk["numeric"], "price_change": mk["scen"].price_change})

    s = np.asarray(statics); r = np.asarray(reacts); tr = np.asarray(truths)
    sig = (np.asarray(highs) - np.asarray(lows)) / (2 * z)
    crps = float(np.mean([scoring.crps_gaussian(r[i], max(sig[i], 1e-6), tr[i])
                          for i in range(len(tr))]))
    return AccuracyReport(
        n=n_markets,
        mae_static=_mae(s, tr), mae_reactive=_mae(r, tr),
        mape_static=scoring.mape(s, tr), mape_reactive=scoring.mape(r, tr),
        bias_static=float(np.mean(s - tr)), bias_reactive=float(np.mean(r - tr)),
        brier_reactive=scoring.brier(r, tr), crps_reactive=crps,
        empirical_coverage=float(np.mean(covered)),
        target_coverage=1.0 - alpha, per_decision=per)


# ==========================================================================
# 2. Обучение снижает ошибку (петля прогноз→факт→калибровка)
# ==========================================================================
@dataclass
class LearningReport:
    n_train: int
    n_test: int
    mae_cold: float
    mae_warm: float
    mape_cold: float
    mape_warm: float
    gain_pct: float
    base_shift: float

    def to_dict(self) -> Dict[str, Any]:
        return {"n_train": self.n_train, "n_test": self.n_test,
                "mae_cold": round(self.mae_cold, 4),
                "mae_warm": round(self.mae_warm, 4),
                "mape_cold": round(self.mape_cold, 4),
                "mape_warm": round(self.mape_warm, 4),
                "gain_pct": round(self.gain_pct, 1),
                "base_shift": round(self.base_shift, 4),
                "verdict": ("обучение снизило ошибку" if self.mae_warm <
                            self.mae_cold else "выигрыша нет")}


def backtest_learning(seed: int = 1, n_markets: int = 16, warm: int = 8,
                      geo: str = "UZ") -> LearningReport:
    """Холодная (смещённая) модель учится на первых ``warm`` исходах и меряется
    на отложенных. Обучение отделено от инференса (train публикует приоры,
    затем инференс их пиннит) — здесь эмулируется тем же ``train``.
    """
    import tempfile
    from pathlib import Path
    from ..decision.store import DecisionStore
    from ..decision.model import ForecastRecord, OutcomeRecord
    from ..decision.learned import LearnedStore
    from ..decision.recalibrate import train

    geo_p = get_geography(geo)
    product = get_product("consumer_credit")
    irm = {r: info[1] for r, info in geo_p.regions.items()}

    mkts = [_market(geo_p, product, irm, m, seed) for m in range(n_markets)]
    # предсказатель — статичный (систематически завышает vs реактивная истина)
    cold = [_static_pred(mk, product, irm) for mk in mkts]
    truths = [mk["truth"] for mk in mkts]

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        dstore = DecisionStore(root=root)
        lstore = LearnedStore(root=root)
        # обучаемся ТОЛЬКО на первых warm парах (train/test split по времени)
        for i in range(warm):
            fc = ForecastRecord(
                geo=geo, product_ref="consumer_credit", family=product.family,
                scenario_hash=f"bt{i}", decision_class="credit:probable:base",
                base_yes_rate=round(cold[i], 6), equilibrium_yes_rate=round(cold[i], 6),
                static_yes_rate=round(cold[i], 6), seed=seed, sample_size=_DEF_AGENTS)
            pid = dstore.append_forecast(fc)
            dstore.append_outcome(geo, OutcomeRecord(
                prediction_id=pid, actual_yes_rate=round(truths[i], 6),
                actual_n=_DEF_AGENTS, source="synthetic_backtest"))
        priors = train(geo, "consumer_credit", now=1.0,
                       decision_store=dstore, learned_store=lstore)

    # отложенная выборка: холодный vs тёплый (с выученным base_shift) прогноз
    test = range(warm, n_markets)
    cold_test = [cold[i] for i in test]
    warm_test = [_static_pred(mkts[i], product, irm, learned=priors) for i in test]
    tt = [truths[i] for i in test]
    mae_cold, mae_warm = _mae(cold_test, tt), _mae(warm_test, tt)
    gain = 100.0 * (mae_cold - mae_warm) / mae_cold if mae_cold > 1e-9 else 0.0
    return LearningReport(n_train=warm, n_test=len(list(test)),
                          mae_cold=mae_cold, mae_warm=mae_warm,
                          mape_cold=scoring.mape(cold_test, tt),
                          mape_warm=scoring.mape(warm_test, tt),
                          gain_pct=gain, base_shift=float(priors.base_shift))


# ==========================================================================
# 3. Discovery восстанавливает известную причинную связь (без ложных)
# ==========================================================================
@dataclass
class DiscoveryReport:
    injected_root: str
    recalled: bool
    false_positives: List[str]
    precision: float
    recall: float
    candidate_edges: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {"injected_root": self.injected_root, "recalled": self.recalled,
                "false_positives": self.false_positives,
                "precision": round(self.precision, 3),
                "recall": round(self.recall, 3),
                "n_candidates": len(self.candidate_edges),
                "verdict": ("нашёл подброшенную связь без ложных срабатываний"
                            if self.recalled and not self.false_positives else
                            ("нашёл связь, но есть ложные" if self.recalled
                             else "подброшенную связь не нашёл"))}


def backtest_discovery(seed: int = 2, n: int = 60, geo: str = "UZ",
                       inject: str = "central_bank.inflation_rate",
                       beta: float = 0.5) -> DiscoveryReport:
    """В остаток исходов зашита ИЗВЕСТНАЯ связь с ``inject``; шумовой рут
    (policy_rate) варьируется, но на остаток НЕ влияет — проверка точности.
    """
    import tempfile
    from pathlib import Path
    from ..decision.store import DecisionStore
    from ..decision.model import ForecastRecord, OutcomeRecord
    from ..causal.discovery import discover, CandidateStore
    from ..causal import graph as cgraph

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        store = DecisionStore(root=root)
        cstore = CandidateStore(root=root)
        center = 0.095
        for i in range(n):
            infl = 0.05 + 0.01 * (i % 10)           # драйвер остатка
            policy = 0.10 + 0.008 * ((i * 3) % 7)    # шум (не влияет на остаток)
            rv = {"central_bank.inflation_rate": infl,
                  "central_bank.policy_rate": policy, "price_change": 0.05,
                  "market.competitor_rate_rel": 1.0, "media.sentiment": 0.0,
                  "market.trust": 0.5}
            fc = ForecastRecord(
                geo=geo, product_ref="consumer_credit", family="credit",
                scenario_hash=f"d{i}", decision_class="credit:probable:base",
                base_yes_rate=0.4, equilibrium_yes_rate=0.4, static_yes_rate=0.4,
                root_vector=rv,
                model_channels={"price": -0.1, "income": 0.0, "risk": 0.0,
                                "afford": 0.0, "demo": 0.0, "comply": 0.0,
                                "feat": 0.0},
                seed=i, sample_size=1000)
            pid = store.append_forecast(fc)
            noise = 0.01 * (((i * 7) % 11) - 5) / 5.0
            actual = 0.4 + beta * (infl - center) + noise
            store.append_outcome(geo, OutcomeRecord(
                prediction_id=pid, actual_yes_rate=actual, actual_n=500,
                source="synthetic_backtest"))
        rep = discover(geo, "consumer_credit", now=1.0, store=store,
                       candidate_store=cstore)

    edges = rep.candidate_edges
    causal_kinds = {"missing", "misspecified"}
    recalled = any(e.root_key == inject and e.kind in causal_kinds for e in edges)
    # ложные: экзогенные не-подброшенные руты, попавшие в кандидаты как причинные
    fps = sorted({e.root_key for e in edges
                  if e.kind in causal_kinds and e.root_key != inject
                  and not e.endogenous})
    n_causal = sum(1 for e in edges if e.kind in causal_kinds and not e.endogenous)
    precision = (1.0 - len(fps) / n_causal) if n_causal else 1.0
    return DiscoveryReport(
        injected_root=inject, recalled=recalled, false_positives=fps,
        precision=precision, recall=1.0 if recalled else 0.0,
        candidate_edges=[e.to_dict() for e in edges])


# ==========================================================================
# 4. Реальные данные — тот же расчёт, внешняя валидность
# ==========================================================================
def score_real(pairs: Sequence[Dict[str, Any]], geo: str = "UZ",
               alpha: float = _ALPHA) -> Dict[str, Any]:
    """Метрики на РЕАЛЬНЫХ парах «решение→факт».

    Каждый элемент: {product_ref, price_change, payment?, price?, numeric{...},
    actual_yes_rate}. Платформа даёт реактивный прогноз + честный интервал,
    сравниваем с реальным фактом. Возвращает те же метрики, что синтетика.
    """
    geo_p = get_geography(geo)
    irm = {r: info[1] for r, info in geo_p.regions.items()}
    z = NormalDist().inv_cdf(1.0 - alpha / 2.0)
    preds, actuals, lows, highs = [], [], [], []
    per: List[Dict[str, Any]] = []
    for i, row in enumerate(pairs):
        product = get_product(row.get("product_ref", "consumer_credit"))
        agents = generate_population(geo_p, int(row.get("n_agents", _DEF_AGENTS)),
                                     int(row.get("seed", i)))
        graph = build_graph(agents, 0)
        scen = Scenario(product=product.family,
                        product_ref=row.get("product_ref", "consumer_credit"),
                        price_change=float(row.get("price_change", 0.0)),
                        payment=float(row.get("payment", 0.0)),
                        price=float(row.get("price", 0.0)))
        numeric = dict(row.get("numeric", {})) or {
            "central_bank.inflation_rate": 0.08, "central_bank.policy_rate": 0.12,
            "market.competitor_rate_rel": 1.0}
        cfg = MarketConfig()
        st, fm, rg = firms_from_intake(numeric, [], product, scen, cfg,
                                       reactive_on=True)
        pred = float(simulate_reactive(agents, scen, product, st, fm, rg, cfg,
                                       irm, graph=graph, seed=0).equilibrium_demand)
        budget = error_budget(agents, scen, product, irm, ensemble_spread=0.0)
        hw = max(z * budget.sigma, 0.015)
        actual = float(row["actual_yes_rate"])
        preds.append(pred); actuals.append(actual)
        lows.append(pred - hw); highs.append(pred + hw)
        per.append({"i": i, "pred": round(pred, 4), "actual": round(actual, 4),
                    "in_interval": bool(pred - hw <= actual <= pred + hw)})
    if not preds:
        return {"n": 0, "error": "нет пар"}
    return {"n": len(preds), "mae": _mae(preds, actuals),
            "mape": scoring.mape(preds, actuals),
            "brier": scoring.brier(preds, actuals),
            "bias": float(np.mean(np.asarray(preds) - np.asarray(actuals))),
            "coverage": scoring.coverage(lows, highs, actuals),
            "target_coverage": 1.0 - alpha, "per_decision": per}


# ==========================================================================
# Оркестратор + бэкфилл леджера + HTML-доказательство
# ==========================================================================
@dataclass
class ProofReport:
    seed: int
    accuracy: Dict[str, Any]
    learning: Dict[str, Any]
    discovery: Dict[str, Any]
    disclaimer: str

    def to_dict(self) -> Dict[str, Any]:
        return {"seed": self.seed, "accuracy": self.accuracy,
                "learning": self.learning, "discovery": self.discovery,
                "disclaimer": self.disclaimer}


_DISCLAIMER = (
    "Проверки 1–3 доказывают ВНУТРЕННЮЮ валидность на синтетической правде: "
    "калибровочное покрытие, снятие смещения реактивом, снижение ошибки обучением "
    "и восстановление известной причинной связи. Это НЕ заявление о реальной "
    "рыночной точности — её подтверждают только реальные исходы, по которым тот же "
    "харнесс (score_real) считает те же метрики.")


def run_backtest(seed: int = 0, n_markets: int = _DEF_MARKETS) -> ProofReport:
    acc = backtest_accuracy(seed=seed, n_markets=n_markets)
    learn = backtest_learning(seed=seed + 1)
    disc = backtest_discovery(seed=seed + 2)
    return ProofReport(seed=seed, accuracy=acc.to_dict(), learning=learn.to_dict(),
                       discovery=disc.to_dict(), disclaimer=_DISCLAIMER)


def backfill_ledger(acc: "AccuracyReport", geo: str = "UZ",
                    store=None) -> int:
    """Записать пары «прогноз(реактив)↔факт(истина)» в леджер, чтобы живые
    вкладки «Точность»/«Причинность» показывали реальные числа. Источник помечен
    ``synthetic_backtest`` — не путать с настоящими исходами. Возвращает число пар.
    """
    from ..decision.store import DecisionStore
    from ..decision.model import ForecastRecord, OutcomeRecord
    st = store or DecisionStore()
    n = 0
    for row in acc.per_decision:
        num = row.get("numeric", {})
        rv = {"central_bank.inflation_rate": num.get("central_bank.inflation_rate", 0.08),
              "central_bank.policy_rate": num.get("central_bank.policy_rate", 0.12),
              "price_change": row.get("price_change", 0.0),
              "market.competitor_rate_rel": num.get("market.competitor_rate_rel", 1.0),
              "media.sentiment": 0.0, "market.trust": 0.5}
        fc = ForecastRecord(
            geo=geo, product_ref="consumer_credit", family="credit",
            scenario_hash=f"backfill{row['market']}",
            decision_class="credit:probable:base",
            base_yes_rate=row["reactive"], equilibrium_yes_rate=row["reactive"],
            static_yes_rate=row["static"], root_vector=rv,
            model_channels={"price": -0.1, "income": 0.0, "risk": 0.0,
                            "afford": 0.0, "demo": 0.0, "comply": 0.0, "feat": 0.0},
            seed=row["market"], sample_size=_DEF_AGENTS)
        pid = st.append_forecast(fc)
        st.append_outcome(geo, OutcomeRecord(
            prediction_id=pid, actual_yes_rate=row["truth"], actual_n=_DEF_AGENTS,
            source="synthetic_backtest"))
        n += 1
    return n


def proof_html(report: ProofReport, real: Optional[Dict[str, Any]] = None) -> str:
    """Самодостаточная HTML-страница доказательства (тёмная тема консоли).

    ``real`` — результат ``score_real`` на настоящих парах «решение→факт»; если
    передан, добавляет раздел ВНЕШНЕЙ валидности (это и есть подтверждение на
    реальных данных, а не на синтетике).
    """
    a, l, d = report.accuracy, report.learning, report.discovery
    def pct(x): return f"{100*x:.1f}%" if isinstance(x, (int, float)) else "—"
    def card(title, rows, accent="#6ee7b7"):
        body = "".join(
            f'<tr><td style="color:#7c92b7">{k}</td>'
            f'<td style="text-align:right;font-family:ui-monospace,Consolas,monospace">{v}</td></tr>'
            for k, v in rows)
        return (f'<div style="background:#111a2b;border:1px solid #22304a;'
                f'border-left:4px solid {accent};border-radius:12px;padding:18px;margin:12px 0">'
                f'<h3 style="margin:0 0 10px;font-size:15px;color:#e8edf5">{title}</h3>'
                f'<table style="width:100%;border-collapse:collapse;font-size:13px">{body}</table></div>')
    acc_card = card("1 · Точность и честность интервала", [
        ("Средняя ошибка (MAE) статичный → реактивный", f"{pct(a['mae_static'])} → {pct(a['mae_reactive'])}"),
        ("Смещение статичный → реактивный", f"{a['bias_static']:+.3f} → {a['bias_reactive']:+.3f}"),
        ("Brier / CRPS (реактив)", f"{a['brier_reactive']:.4f} / {a['crps_reactive']:.4f}"),
        ("Покрытие интервала (факт / цель)", f"{pct(a['empirical_coverage'])} / {pct(a['target_coverage'])}"),
        ("Вердикт", a["verdict_bias"] + "; " + a["verdict_coverage"]),
    ])
    learn_card = card("2 · Обучение снижает ошибку", [
        ("Пар на обучение / на тест", f"{l['n_train']} / {l['n_test']}"),
        ("Средняя ошибка (MAE) до → после обучения", f"{pct(l['mae_cold'])} → {pct(l['mae_warm'])}"),
        ("Снижение ошибки", f"{l['gain_pct']:.1f}%"),
        ("Выученная поправка base_shift", f"{l['base_shift']:+.4f}"),
        ("Вердикт", l["verdict"]),
    ], "#f5d565")
    disc_card = card("3 · Восстановление причинной связи", [
        ("Подброшенная связь", d["injected_root"]),
        ("Найдена (recall)", "да" if d["recalled"] else "нет"),
        ("Ложные срабатывания", ", ".join(d["false_positives"]) or "нет"),
        ("Precision / Recall", f"{d['precision']:.2f} / {d['recall']:.2f}"),
        ("Вердикт", d["verdict"]),
    ], "#e879f9")
    real_card = ""
    if real and real.get("n"):
        real_card = card("4 · Реальные данные (внешняя валидность)", [
            ("Пар «решение → факт»", real["n"]),
            ("Средняя ошибка (MAE)", pct(real.get("mae", 0))),
            ("Смещение", f"{real.get('bias', 0):+.3f}"),
            ("Покрытие интервала (факт / цель)",
             f"{pct(real.get('coverage', 0))} / {pct(real.get('target_coverage', 0))}"),
        ], "#58a6ff")
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Iki — доказательство точности (бэктест)</title></head>
<body style="margin:0;background:#0a0f1a;color:#e8edf5;font-family:'Segoe UI',system-ui,sans-serif;line-height:1.55">
<div style="max-width:820px;margin:0 auto;padding:34px 24px">
<h1 style="font-size:26px;margin:0 0 6px">Доказательство точности Iki — бэктест</h1>
<p style="color:#7c92b7;margin:0 0 6px">Воспроизводимо, детерминированно от seed={report.seed}. Каждая проверка — эксперимент, а не декларация.</p>
{acc_card}{learn_card}{disc_card}{real_card}
<div style="background:#0e1626;border:1px solid #22304a;border-radius:12px;padding:16px;margin-top:16px;color:#7c92b7;font-size:12.5px">
<b style="color:#e3b341">Честная оговорка.</b> {report.disclaimer}
{"<br><br><b style='color:#6ee7b7'>Есть раздел 4 на реальных данных</b> — это подтверждение на настоящих исходах, а не на синтетике." if real_card else ""}</div>
</div></body></html>"""
