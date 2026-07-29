"""Автономный аналитик — анализ БЕЗ запроса пользователя (второй режим автопилота).

`autopilot.answer` отвечает, когда пользователь спросил. `autoscan` работает наоборот:
запроса нет — Iki сама берёт подключённые данные клиента (леджер интеграций) и
внешний рыночный контур, и выдаёт СВОДКУ тревог и рекомендаций по измерениям, которые
владелец мог не заметить:

  внутреннее      что происходит внутри компании по её же данным (концентрация,
                  провалы, масштаб, перекосы)
  развитие        что мешает росту (узкие места, которых владелец не видит)
  готовность      устойчива ли компания к сдвигу рынка (широта базы)
  конкуренты      вероятные ходы конкурентов (реактивная модель)
  материалы       риски по ценам на сырьё/материалы (внешний контур)

Каждая тревога — не лозунг, а вывод ИЗ ДАННЫХ: несёт наблюдение, оценку, рекомендацию,
уровень уверенности и ОСНОВАНИЕ (какие данные к ней привели) — стеклянный ящик, как
и весь Iki. Пустых фраз без опоры на данные модуль не выдаёт.

Тяжёлые части (реактивная игра, внешний контур) инъектируются, поэтому весь скан
детерминирован и тестируется офлайн.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

SEVERITY_ORDER = {"critical": 0, "watch": 1, "info": 2}


@dataclass
class Signal:
    """Одна тревога/наблюдение автономного скана — вывод из данных, не лозунг."""

    dimension: str            # internal | development | readiness | competitors | materials
    observation: str          # ЧТО замечено (по данным)
    assessment: str           # оценка (чем это важно / куда двигает)
    recommendation: str       # ЧТО делать
    severity: str = "info"    # info | watch | critical
    confidence: float = 0.5   # 0..1
    basis: List[str] = field(default_factory=list)   # какие данные → к этому выводу

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AutoScanReport:
    """Сводка автономного анализа: заголовок + отсортированные тревоги."""

    headline: str
    signals: List[Signal]
    n_records_analyzed: int
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"headline": self.headline, "n_records_analyzed": self.n_records_analyzed,
                "note": self.note,
                "signals": [s.to_dict() for s in self.signals]}


# --------------------------------------------------------------- утилиты по данным
def _props(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Вытащить смапленные свойства из записей леджера приёма."""
    out = []
    for r in records:
        p = r.get("props") if isinstance(r, dict) else None
        if isinstance(p, dict) and p:
            out.append(p)
    return out


def _numeric_and_categorical(rows: List[Dict[str, Any]]) -> Tuple[List[str], List[str]]:
    """Разделить поля на числовые и категориальные по содержимому."""
    num, cat = set(), set()
    for row in rows:
        for k, v in row.items():
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)):
                num.add(k)
            elif isinstance(v, str) and v:
                cat.add(k)
    return sorted(num), sorted(cat)


def _group_totals(rows, cat_field, num_field) -> Dict[str, float]:
    totals: Dict[str, float] = {}
    for row in rows:
        g = row.get(cat_field)
        v = row.get(num_field)
        if isinstance(g, str) and isinstance(v, (int, float)) and not isinstance(v, bool):
            totals[g] = totals.get(g, 0.0) + float(v)
    return totals


# --------------------------------------------------------------- анализаторы
def _scan_internal(rows: List[Dict[str, Any]]) -> List[Signal]:
    """Реальные наблюдения из подключённых данных: концентрация, перекос, масштаб."""
    signals: List[Signal] = []
    if not rows:
        return signals
    nums, cats = _numeric_and_categorical(rows)
    if not nums or not cats:
        return signals
    num_field, cat_field = nums[0], cats[0]
    totals = _group_totals(rows, cat_field, num_field)
    if not totals:
        return signals
    grand = sum(totals.values()) or 1.0
    top_group, top_val = max(totals.items(), key=lambda kv: kv[1])
    share = top_val / grand
    if share >= 0.5:
        signals.append(Signal(
            dimension="internal",
            observation=f"«{top_group}» даёт {share*100:.0f}% всего «{num_field}» "
                        f"({len(totals)} значений по «{cat_field}»)",
            assessment="высокая концентрация: бизнес держится на одном сегменте — "
                       "падение здесь бьёт непропорционально",
            recommendation=f"снизить зависимость от «{top_group}»: развивать "
                           "недопредставленные сегменты",
            severity="critical" if share >= 0.7 else "watch",
            confidence=0.8,
            basis=[f"подключённые данные: сумма «{num_field}» по «{cat_field}»"]))
    elif len(totals) <= 3:
        # с ≤2 группами доля лидера математически ВСЕГДА ≥50% (принцип Дирихле:
        # 1 группа → 100%, 2 группы → max/sum≥50%), поэтому ветка выше забирала
        # это условие себе и «узкая база» была недостижима. С порогом 3 ветка
        # реально срабатывает: 3 примерно равные группы дают share≈33% (<50%).
        signals.append(Signal(
            dimension="internal",
            observation=f"данные покрывают всего {len(totals)} значения «{cat_field}»",
            assessment="узкая база — мало разнообразия в подключённых данных",
            recommendation="подключить более широкий срез (больше регионов/продуктов/"
                           "клиентов), чтобы анализ опирался на полную картину",
            severity="watch", confidence=0.6,
            basis=["подключённые данные: число различных групп"]))
    return signals


def _scan_readiness(rows: List[Dict[str, Any]]) -> List[Signal]:
    """Готовность к сдвигу рынка — из широты и равномерности базы данных."""
    if not rows:
        return []
    nums, cats = _numeric_and_categorical(rows)
    if not nums or not cats:
        return []
    totals = _group_totals(rows, cats[0], nums[0])
    if not totals:
        return []
    grand = sum(totals.values()) or 1.0
    shares = sorted((v / grand for v in totals.values()), reverse=True)
    # индекс концентрации (Херфиндаль): выше → уязвимее к шоку
    hhi = sum(s * s for s in shares)
    if hhi >= 0.5:
        return [Signal(
            dimension="readiness",
            observation=f"индекс концентрации базы (HHI) = {hhi:.2f}",
            assessment="при таком перекосе рыночный шок в одном сегменте "
                       "непропорционально просаживает всю компанию — низкая готовность",
            recommendation="диверсифицировать выручку до HHI < 0.3 перед входом в "
                           "нестабильную фазу рынка",
            severity="watch", confidence=0.7,
            basis=["подключённые данные: распределение долей сегментов"])]
    return [Signal(
        dimension="readiness",
        observation=f"база достаточно диверсифицирована (HHI = {hhi:.2f})",
        assessment="равномерное распределение смягчает локальные рыночные шоки",
        recommendation="держать диверсификацию при масштабировании",
        severity="info", confidence=0.6,
        basis=["подключённые данные: распределение долей сегментов"])]


def real_competitor_firms(competitor_signals: Optional[List[Dict[str, Any]]]
                           ) -> List[Dict[str, Any]]:
    """Реально отслеживаемые/обнаруженные конкуренты (Фаза D/D2, ``iki.competitors``)
    → формат ``market.competitors`` (см. ``engine.reactive.real_competitors_as_dicts``).

    Интенсивность = число реальных сигналов о конкуренте (упоминания в
    новостях + структурные изменения его публичной страницы) в ``competitor_signals``
    (``iki.competitors.recent_signals``) — это и есть «глубина связи»: разведка
    больше не остаётся отдельной, не влияющей сводкой, её сигналы двигают вес
    конкурента в равновесии Нэша/реактивной симуляции. Конкурент без единого
    сигнала в переданном окне сюда не попадает (нечем обосновать реальный вес) —
    честная граница, не «додумываем» интенсивность на пустом месте."""
    if not competitor_signals:
        return []
    counts: Dict[str, int] = {}
    names: Dict[str, str] = {}
    for sig in competitor_signals:
        cid = sig.get("competitor_id")
        if not cid:
            continue
        counts[cid] = counts.get(cid, 0) + 1
        names.setdefault(cid, sig.get("competitor_name", ""))
    if not counts:
        return []
    entries = sorted(((cid, names[cid], float(n)) for cid, n in counts.items()),
                     key=lambda t: -t[2])
    from .engine.reactive import real_competitors_as_dicts
    return real_competitors_as_dicts(entries, comp_price=1.0)


def _scan_competitors(rows: List[Dict[str, Any]],
                      competitor_runner: Optional[Callable] = None,
                      competitor_signals: Optional[List[Dict[str, Any]]] = None
                      ) -> List[Signal]:
    """Ход конкурентов по РАВНОВЕСИЮ НЭША — самый вероятный рациональный исход.

    Не «типовой коридор», а игровое равновесие: конкуренты итеративно выбирают
    best-response (argmax прибыли), сходятся к Нэшу. Это и есть прогноз с наибольшей
    вероятностью при рациональных игроках (теория игр). При наличии реальных
    отслеживаемых/обнаруженных конкурентов (``competitor_signals``) игроки —
    РЕАЛЬНЫЕ компании (имя + вес по частоте сигналов), не безымянные архетипы."""
    nums, _ = _numeric_and_categorical(rows)
    if not nums:
        return []
    vals = [row[nums[0]] for row in rows
            if isinstance(row.get(nums[0]), (int, float)) and not isinstance(row.get(nums[0]), bool)]
    if not vals:
        return []
    ref = sum(vals) / len(vals)     # ориентир «цены/чека» из подключённых данных
    real_firms = real_competitor_firms(competitor_signals)
    eq = _competitor_equilibrium(competitor_runner, real_firms)
    if not eq:
        return []
    our_share = eq["our_share"]
    rivals = ", ".join(f"{lbl} {p*ref:.0f}" for lbl, p in eq["rival_prices"].items())
    nash = eq.get("eq_type") == "nash"
    full = eq.get("method") == "reactive"
    sev = "critical" if our_share < 0.25 else ("watch" if our_share < 0.4 else "info")
    # богатая динамика — только у полной реактивной симуляции
    extra = ""
    if full:
        shift = eq.get("demand_shift", 0.0)
        extra = (f" Спрос после реакции рынка сдвигается на {shift*100:+.0f}пп "
                 f"(доверие {eq.get('trust', 0):.2f}, режим «{eq.get('regime', 'normal')}»).")
    real = eq.get("real_competitors", False)
    src = ("полная реактивная симуляция на синтетической популяции (доверие/СМИ/"
           "регулятор/соц-диффузия) + равновесие Нэша" if full else
           "равновесие Нэша (best-response игра конкурентов, engine.market_game)")
    if real:
        src += f", игроки — {len(eq['rival_prices'])} реально отслеживаемых/обнаруженных конкурентов (вес по частоте сигналов разведки)"
    return [Signal(
        dimension="competitors",
        observation=f"равновесие: конкуренты сойдутся к ценам ({rivals}) вокруг "
                    f"вашего ориентира ~{ref:.0f}; ваша доля рынка ≈{our_share*100:.0f}%."
                    + extra,
        assessment=("это самый вероятный рациональный исход игры" if nash else
                    "игра не сошлась к чистому равновесию — рынок циклит, прогноз менее "
                    "устойчив") + (". Низкая доля — вас выдавливают ценой"
                                   if our_share < 0.4 else ""),
        recommendation="готовить ответ на равновесный ход конкурентов (цена/бренд/"
                       "дифференциация), не догоняя дискаунтера в лоб",
        severity=sev,
        confidence=(0.8 if real and nash and full else 0.75) if (nash and full) else (0.7 if nash else 0.45),
        basis=[f"ориентир из данных (среднее «{nums[0]}») + {src}"])]


def _competitor_equilibrium(runner: Optional[Callable] = None,
                            real_firms: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Равновесие конкурентов: полная реактивная симуляция → фолбэк на Нэш-игру.

    ``real_firms`` (см. ``real_competitor_firms``) — реально отслеживаемые/
    обнаруженные конкуренты вместо безымянных архетипов, если есть сигналы."""
    if runner is not None:
        return runner()
    try:
        eq = reactive_competitors(real_firms=real_firms)   # полная симуляция (пункт 1)
        if eq:
            return eq
    except Exception:
        pass
    return nash_competitors(real_firms=real_firms)          # лёгкая ценовая игра (тот же Нэш)


def reactive_competitors(geo: str = "UZ", sample_size: int = 500,
                         n_competitors: int = 3, periods: int = 8,
                         real_firms: Optional[List[Dict[str, Any]]] = None
                         ) -> Optional[Dict[str, Any]]:
    """ПОЛНАЯ реактивная симуляция конкурентов на синтетической популяции (пункт 1).

    Поверх ценовой игры Нэша добавляет то, чего нет в лёгком решателе: спрос считается
    прогоном АГЕНТОВ (не логит-доля), плюс петли доверия/СМИ, регулятор и социальная
    диффузия по графу связей. Возвращает равновесные цены, нашу долю, СДВИГ СПРОСА
    после реакции рынка, доверие и режим. Нет данных по гео → None (фолбэк на Нэш).

    ``real_firms`` (см. ``engine.reactive.real_competitors_as_dicts``) — если
    заданы, игроки-конкуренты — РЕАЛЬНЫЕ отслеживаемые/обнаруженные компании
    (имя + вес по частоте сигналов разведки), а не безымянные архетипы."""
    from .geo import get_geography
    from .population.generator import generate_population
    from .engine.products import get_product
    from .models import Scenario
    from .engine.market_models import MarketConfig
    from .engine.reactive import simulate_reactive, firms_from_intake
    from .engine.social import build_graph

    g = get_geography(geo)
    irm = {r: info[1] for r, info in g.regions.items()}
    agents = generate_population(g, sample_size, 3)
    prod = get_product("goods_normal")
    scen = Scenario(product=prod.family, product_ref="goods_normal",
                    price_change=0.0, price=6_000_000, payment=0)
    cfg = MarketConfig()
    numeric = {"market.competitors": real_firms} if real_firms else {"market.n_competitors": n_competitors}
    state, firms, reg = firms_from_intake(numeric, None, prod, scen, cfg, True)
    sg = build_graph(agents, 0)
    eq = simulate_reactive(agents, scen, prod, state, firms, reg, cfg, irm, sg,
                           periods=periods, seed=0)
    labels = eq.firm_labels or [f"фирма{i}" for i in range(len(eq.prices_star))]
    prices = eq.prices_star
    if not prices:
        return None
    return {
        "method": "reactive",
        "eq_type": eq.equilibrium_type,
        "our_price": float(prices[0]),
        "our_share": float(eq.our_share_traj[-1]) if eq.our_share_traj else 0.0,
        "rival_prices": {labels[i]: float(prices[i]) for i in range(1, len(prices))},
        "demand_shift": round(eq.equilibrium_demand - eq.static_demand, 4),
        "trust": round(eq.trust_star, 3),
        "sentiment": round(eq.sentiment_star, 3),
        "regime": eq.regime_star,
        "real_competitors": bool(real_firms),
    }


def nash_competitors(n: int = 3, our_price: float = 1.0, iters: int = 60,
                     real_firms: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Решить ценовую игру олигополии до равновесия Нэша (итерация best-response).

    Работает в НОРМАЛИЗОВАННОМ ценовом пространстве (вокруг 1.0 = рыночный ориентир);
    вызывающий масштабирует к абсолюту. Наша цена фиксирована (ход клиента), конкуренты
    best-response'ят по прибыли. Сходимость → чистый Нэш; иначе — цикл (честно помечаем).

    ``real_firms`` — см. ``reactive_competitors``: реальные отслеживаемые/
    обнаруженные конкуренты вместо безымянных архетипов, если заданы.
    """
    import numpy as np
    from .engine.market_game import best_response, market_share
    from .engine.market_models import FirmSpec, MarketConfig, RegulatorSpec
    from .engine.reactive import build_competitors, synthesize_competitors

    cfg = MarketConfig()
    reg = RegulatorSpec()                          # выключен → чистая игра фирм
    ours = FirmSpec(firm_id="ours", label="Вы", is_ours=True, price0=our_price,
                    cost=0.6, grid=(our_price,), weight=1.0, objective="profit")
    rivals = (build_competitors({"market.competitors": real_firms}, our_price) if real_firms
             else synthesize_competitors(our_price, n))
    firms = [ours] + rivals
    prices = np.array([f.price0 for f in firms], dtype=float)
    weights = np.array([f.weight for f in firms], dtype=float)
    eq_type = "cycle"
    for _ in range(iters):
        nxt = prices.copy()
        for k in range(len(firms)):
            br = best_response(k, prices, firms, cfg, reg)
            nxt[k] = prices[k] + cfg.step * (br - prices[k])    # демпфирование → устойчивость
        dp = float(np.max(np.abs(nxt - prices)))
        prices = nxt
        if dp < cfg.eps_price:
            eq_type = "nash"
            break
    shares = market_share(prices, weights, cfg.gamma)
    return {
        "eq_type": eq_type,
        "our_price": float(our_price),
        "our_share": float(shares[0]),
        "rival_prices": {firms[i].label: float(prices[i]) for i in range(1, len(firms))},
        "rival_shares": {firms[i].label: float(shares[i]) for i in range(1, len(firms))},
        "real_competitors": bool(real_firms),
    }


#: домены внешнего контура и слова-подсказки в данных клиента. Список открытый —
#: пополняется без переработки ядра; «прочее» ловит всё, что не распозналось.
_DOMAIN_HINTS: List[Tuple[str, Tuple[str, ...]]] = [
    ("недвижимость", ("аренд", "rent", "кварт", "недвиж", "property", "жиль", "площад", "м2")),
    ("розница/товары", ("продаж", "sku", "товар", "остат", "склад", "retail", "sales", "sku")),
    ("финансы/инвестиции", ("кредит", "депозит", "инвест", "ставк", "портфел", "актив", "loan")),
    ("материалы/сырьё", ("металл", "сырь", "material", "цемент", "топлив", "нефт", "сталь", "cost")),
    ("логистика", ("достав", "логист", "перевоз", "fleet", "shipment", "склад")),
    ("энергетика", ("энерг", "электр", "газ", "kwh", "тариф")),
    ("сельское хозяйство", ("урожай", "зерн", "агро", "harvest", "хлопок", "cotton")),
]


def _resolve_priorities(rows: List[Dict[str, Any]]) -> List[str]:
    """Iki САМА определяет, какие внешние темы приоритетны — из данных клиента.

    Смотрит имена полей и текстовые значения, считает совпадения по доменам, ранжирует.
    Домены не ограничены заранее: список ``_DOMAIN_HINTS`` открыт, «прочее» — фолбэк.
    """
    # раньше строковые значения строки склеивались ЗАНОВО на каждый её ключ
    # (``for row in rows for k in row``) — широкая строка (много полей) весила
    # в счёте в разы больше узкой независимо от реальной представленности домена.
    # Теперь текст строки собирается ОДИН раз, вне зависимости от числа полей.
    text = " ".join(
        " ".join(str(k) for k in row) + " " +
        " ".join(str(v) for v in row.values() if isinstance(v, str))
        for row in rows).lower()
    scored = []
    for domain, hints in _DOMAIN_HINTS:
        hits = sum(text.count(h) for h in hints)
        if hits:
            scored.append((hits, domain))
    scored.sort(reverse=True)
    priorities = [d for _, d in scored]
    if not priorities:
        priorities = ["макрорынок", "материалы/цены", "конкуренты"]  # безопасный дефолт
    return priorities[:4]


def _scan_external(rows: List[Dict[str, Any]],
                   external: Optional[Dict[str, Any]],
                   external_provider: Optional[Callable] = None) -> List[Signal]:
    """Внешний контур: приоритеты (из данных) → живой провайдер новостей/цен → тревоги.

    Провайдер инъектируется (тесты/офлайн). Живой — новости/шумиха/цены со всего мира;
    что именно тянуть, определяют приоритеты, выведенные из данных клиента."""
    if not rows:
        return []
    priorities = _resolve_priorities(rows)
    signals: List[Signal] = [Signal(
        dimension="external",
        observation="приоритетные внешние темы для вас: " + ", ".join(priorities),
        assessment="Iki будет отслеживать мировой контур именно по этим темам "
                   "(определено по вашим данным, список не ограничен)",
        recommendation="подтвердите приоритеты или добавьте свои — фокус внешнего "
                       "мониторинга подстроится",
        severity="info", confidence=0.7,
        basis=["домены выведены из имён полей и значений подключённых данных"])]

    # живой внешний контур (новости/события/цены), если провайдер подключён
    items: List[Dict[str, Any]] = []
    if external_provider is not None:
        try:
            items = list(external_provider(priorities) or [])
        except Exception:
            items = []
    # обратная совместимость: статически поданные цены материалов
    for it in (external or {}).get("material_prices", []) or []:
        items.append({"topic": "материалы/сырьё", "headline": f"цена «{it.get('name','материал')}»",
                      "impact": "up" if (it.get("change_pct") or 0) > 0 else "down",
                      "magnitude": abs(it.get("change_pct") or 0)})

    for it in items:
        mag = it.get("magnitude")
        headline = it.get("headline", "событие")
        topic = it.get("topic", "внешнее")
        impact = it.get("impact", "neutral")
        # значимость: явная magnitude ≥5, либо помеченное как важное
        big = (isinstance(mag, (int, float)) and abs(mag) >= 5) or it.get("important")
        if not big:
            continue
        up = impact == "up"
        signals.append(Signal(
            dimension="external",
            observation=(f"{topic}: {headline}" + (f" ({mag:+.0f}%)" if isinstance(mag, (int, float)) else "")),
            assessment=("рост/давление — угроза марже или спросу" if up else
                        "снижение — возможность (запас, пересмотр цен)"),
            recommendation=("захеджировать/законтрактовать заранее" if up else
                            "рассмотреть использование окна"),
            severity="critical" if (isinstance(mag, (int, float)) and abs(mag) >= 15) else "watch",
            confidence=0.6,
            basis=[f"внешний контур (тема «{topic}»)"]))
    return signals


#: изменение объёма страницы конкурента (слов) начиная с которого сигнал
#: поднимается до "требует внимания", а не остаётся фоновой информацией --
#: небольшая правка опечатки не то же самое, что переписанный прайс-лист
_PAGE_CHANGE_WATCH_THRESHOLD = 20


def _scan_competitor_signals(competitor_signals: Optional[List[Dict[str, Any]]]
                             ) -> List[Signal]:
    """Реальные сигналы конкурентной разведки (см. iki.competitors_daemon,
    Фаза D) -- упоминания конкурентов в мировых новостях и структурные
    изменения их публичных страниц -- как часть единой сводки автономного
    анализа (Фаза E: синтез). Не требует подключённых внутренних данных
    (``rows``) -- это НАБЛЮДЕНИЯ ИЗВНЕ, они актуальны сами по себе."""
    out: List[Signal] = []
    for sig in (competitor_signals or []):
        name = sig.get("competitor_name") or "конкурент"
        kind = sig.get("type")
        if kind == "mention":
            ev = sig.get("event") or {}
            out.append(Signal(
                dimension="competitors",
                observation=f"«{name}» упомянут в мировых новостях: «{ev.get('headline', '')}»",
                assessment="упоминание в новостях — не обязательно значимое событие, "
                           "но стоит проверить контекст",
                recommendation="прочитать источник, оценить, требует ли это реакции",
                severity="info", confidence=0.5,
                basis=[f"упоминание в контуре событий (конкурент «{name}»)"]))
        elif kind == "page_change":
            prev_wc = sig.get("previous_word_count", 0)
            cur_wc = sig.get("current_word_count", 0)
            delta = cur_wc - prev_wc
            out.append(Signal(
                dimension="competitors",
                observation=(f"публичная страница «{name}» изменилась: было {prev_wc} "
                            f"слов, стало {cur_wc} ({delta:+d})"),
                assessment="структурное изменение объёма текста — ЧТО именно изменилось "
                          "(цена/ассортимент/редизайн), сама платформа не утверждает",
                recommendation="открыть страницу конкурента и сравнить вручную",
                severity=("watch" if abs(delta) >= _PAGE_CHANGE_WATCH_THRESHOLD else "info"),
                confidence=0.55,
                basis=[f"снимок публичной страницы (конкурент «{name}»)"]))
    return out


#: ниже какой уверенности совпадение с причинным графом СЛИШКОМ слабое, чтобы
#: пристёгивать его к статистической находке -- тот же порог, что честный
#: отказ офлайн-резолвера (см. iki/atlas/scenario.py::_offline_resolve)
_CAUSAL_GROUNDING_MIN_CONFIDENCE = 0.35

#: наблюдение _scan_internal/_scan_readiness составлено из ИМЁН ПОЛЕЙ схемы
#: клиентских данных ("«revenue» по «region»") -- это НЕ то же самое, что
#: естественный бизнес-язык каталога доменов ("концентрация выручки на одном
#: направлении"), и резолвер по чистому тексту наблюдения часто честно не
#: находит совпадения выше порога, хотя нужный домен РЕАЛЬНО есть в каталоге
#: (проверено вручную: "высокая концентрация выручки риск зависимость от
#: клиента" находит "Концентрация выручки на одном направлении или локации"
#: с уверенностью 45%, а голое "«Ташкент» даёт 80% всего «revenue»..." -- нет).
#: Добавляем родовую бизнес-лексику измерения ПЕРЕД именами полей из данных,
#: чтобы резолвер имел то же качество совпадения, что и человек, пишущий
#: запрос своими словами.
_DIMENSION_QUERY_HINTS: Dict[str, str] = {
    "internal": "концентрация выручки риск зависимость от одного клиента сегмента",
    "readiness": "готовность устойчивость диверсификация риск рыночного шока",
}


def _causal_query_for(signal: Signal) -> str:
    """Запрос для резолвера графа: родовая лексика измерения + имена полей/
    групп из самого наблюдения (в кавычках-ёлочках) -- не просто голый текст
    наблюдения (см. комментарий выше про разрыв "имя поля" vs "бизнес-язык")."""
    hint = _DIMENSION_QUERY_HINTS.get(signal.dimension, "")
    quoted = re.findall(r"«([^»]+)»", signal.observation)
    return (hint + " " + " ".join(quoted)).strip()


def _ground_in_causal_graph(signal: Signal, mechanisms: Any) -> Signal:
    """Обогатить статистическую находку (концентрация/узость базы) РЕАЛЬНЫМ
    причинным доменом из графа механизмов (2700 бизнес-доменов) — вместо
    общего утверждения "высокая концентрация: бизнес держится на одном
    сегменте" даёт конкретно: какой домен каталога ближе всего к этой
    ситуации и сколько у него реальных причинных факторов в графе.

    Честная граница: это НАВОДКА на релевантный участок графа (текстовое
    совпадение наблюдения с описанием домена), не причинный вывод "X вызывает
    Y" — само по себе совпадение темы не проверяет причинность, только
    указывает, где в графе искать. Слабое совпадение (< 35%, тот же порог,
    что и everywhere else в резолвере) не пристёгивается вовсе — лучше
    ничего не добавить, чем выдать шум за причину."""
    if mechanisms is None:
        return signal
    try:
        from .atlas.scenario import resolve_atlas_query
    except Exception:
        return signal
    try:
        spec = resolve_atlas_query(_causal_query_for(signal), mechanisms, mode="offline")
    except Exception:
        return signal
    if spec.target_key is None or spec.confidence < _CAUSAL_GROUNDING_MIN_CONFIDENCE:
        return signal
    signal.basis.append(
        f"причинный граф: домен «{spec.target_label}» (совпадение "
        f"{spec.confidence*100:.0f}%, {len(spec.levers)} факторов в графе)")
    return signal


# ------------------------------------------------------------------ оркестратор
def run_autoscan(records: List[Dict[str, Any]], *,
                 external: Optional[Dict[str, Any]] = None,
                 external_provider: Optional[Callable] = None,
                 competitor_runner: Optional[Callable] = None,
                 competitor_signals: Optional[List[Dict[str, Any]]] = None,
                 mechanisms: Any = None) -> AutoScanReport:
    """Автономный анализ: подключённые данные + внешний рынок + конкурентная
    разведка → единая сводка тревог и рекомендаций (Фаза E: синтез фаз A-D).

    Без запроса пользователя. Конкуренты — равновесие Нэша (теория игр, самый
    вероятный исход) ПЛЮС реальные наблюдения (упоминания в новостях, изменения
    публичных страниц — ``competitor_signals``, см. iki.competitors.recent_signals).
    Внешний контур — приоритеты из данных + живой провайдер новостей/цен
    (``external_provider``, инъектируется). Тревоги — из реальных данных; нет
    данных → честный ответ, без выдумки.

    ``mechanisms`` (см. iki.brain.stores.MechanismStore.load_active) — реальный
    граф механизмов (2700 бизнес-доменов); если передан, статистические
    находки (концентрация/узость базы) получают причинную привязку к
    реальному домену графа (см. _ground_in_causal_graph) — глубина понимания
    внутренних данных, не только статистика поверх чисел."""
    rows = _props(records)
    signals: List[Signal] = []
    signals += _scan_internal(rows)
    signals += _scan_readiness(rows)
    signals += _scan_competitors(rows, competitor_runner, competitor_signals)
    signals += _scan_external(rows, external, external_provider)
    signals += _scan_competitor_signals(competitor_signals)

    if mechanisms:
        for s in signals:
            if s.dimension in ("internal", "readiness"):
                _ground_in_causal_graph(s, mechanisms)

    signals.sort(key=lambda s: (SEVERITY_ORDER.get(s.severity, 3), -s.confidence))

    has_data = bool(rows) or bool(competitor_signals)
    if not has_data:
        headline = "Нет подключённых данных для анализа"
        note = ("Подключите источники и синхронизируйте их — тогда автономный анализ "
                "пойдёт по вашим реальным данным.")
    else:
        crit = sum(1 for s in signals if s.severity == "critical")
        watch = sum(1 for s in signals if s.severity == "watch")
        extra = (f", сигналов конкурентной разведки: {len(competitor_signals)}"
                 if competitor_signals else "")
        headline = (f"Проанализировано записей: {len(rows)}{extra}. "
                    f"Критичных сигналов: {crit}, к вниманию: {watch}")
        note = "Тревоги выведены из подключённых данных, рыночной модели и конкурентной разведки."
    return AutoScanReport(headline=headline, signals=signals,
                          n_records_analyzed=len(rows), note=note)


#: БЕСПЛАТНЫЙ новостной контур из коробки — Google News RSS (без ключа, любой запрос,
#: любой язык/гео). Iki ищет по приоритетам, выведенным из данных клиента.
_GNEWS = "https://news.google.com/rss/search?q={q}&hl=ru&gl=UZ&ceid=UZ:ru"
_GNEWS_TOP = "https://news.google.com/rss?hl=ru&gl=UZ&ceid=UZ:ru"

#: поисковый запрос под каждый приоритет (домен → слова для новостного поиска)
_TOPIC_QUERY = {
    "недвижимость": "недвижимость рынок жилья",
    "розница/товары": "розница потребительский спрос цены",
    "финансы/инвестиции": "финансы инвестиции ставка ЦБ",
    "материалы/сырьё": "цены на сырьё металл нефть материалы",
    "логистика": "логистика перевозки поставки",
    "энергетика": "энергетика цены газ электричество",
    "сельское хозяйство": "урожай агро цены продовольствие",
    "макрорынок": "экономика рынок",
    "материалы/цены": "цены на сырьё",
    "конкуренты": "рынок конкуренция отрасль",
}


def _default_free_feeds(priorities: List[str]) -> List[Tuple[str, str]]:
    """(тема, RSS-URL) для бесплатных лент: Google News по приоритетам + топ мира."""
    from urllib.parse import quote
    feeds: List[Tuple[str, str]] = []
    for p in priorities[:3]:
        q = _TOPIC_QUERY.get(p, p.replace("/", " "))
        feeds.append((p, _GNEWS.format(q=quote(q))))
    feeds.append(("мировые новости", _GNEWS_TOP))       # общая «шумиха мира»
    return feeds


_FEED_NOISE = {"google новости", "google news", "новости", ""}


def _parse_rss_titles(text: str) -> List[str]:
    """Заголовки НОВОСТЕЙ (из <item>), а не название ленты."""
    import html
    import re
    items = re.findall(r"<item[ >].*?</item>", text, re.IGNORECASE | re.DOTALL)
    blocks = items if items else [text]                 # atom/нестандарт → по всему тексту
    out = []
    for block in blocks[:12]:
        m = re.search(r"<title>(.*?)</title>", block, re.IGNORECASE | re.DOTALL)
        if not m:
            continue
        raw = m.group(1)
        # CDATA снимаем ДО вырезания тегов: иначе <![CDATA[Текст]]> целиком
        # матчится regex'ом тегов (нет '>' внутри) и заголовок обнуляется —
        # частый формат в кастомных лентах (IKI_NEWS_RSS). html.unescape —
        # иначе в заголовках Google News остаётся буквальное "&amp;amp;".
        raw = raw.replace("<![CDATA[", "").replace("]]>", "")
        title = html.unescape(re.sub(r"<[^>]+>", "", raw)).strip()
        if title and title.lower() not in _FEED_NOISE:
            out.append(title)
    return out


def live_external_provider(priorities: List[str], *,
                           fetch_fn: Optional[Callable[[str], str]] = None
                           ) -> List[Dict[str, Any]]:
    """Живой внешний контур: мировые новости/газеты по приоритетам — БЕСПЛАТНО из коробки.

    По умолчанию тянет Google News RSS (без ключа, любой домен) по приоритетам,
    выведенным из данных клиента. Свои ленты — через ``IKI_NEWS_RSS`` (через запятую).
    SSRF-safe, с таймаутом, fail-safe (недоступность → пусто, не падение). ``fetch_fn``
    инъектируется в тестах, чтобы не ходить в сеть."""
    import os
    env = [u.strip() for u in os.environ.get("IKI_NEWS_RSS", "").split(",") if u.strip()]
    if env:
        feeds = [(None, u) for u in env[:5]]            # свои ленты — тему матчим по тексту
    else:
        feeds = _default_free_feeds(priorities)         # бесплатные ленты из коробки
    if fetch_fn is None:
        from .integrations.transports import rest_transport
        fetch_fn = rest_transport(timeout=6.0, max_bytes=400_000)
    out: List[Dict[str, Any]] = []
    for topic, url in feeds:
        try:
            text = fetch_fn(url)
        except Exception:
            continue
        for title in _parse_rss_titles(text):
            if topic is None:                           # своя лента: тема по совпадению слов
                low = title.lower()
                topic2 = next((p for p in priorities
                               if any(w in low for w in p.lower().split("/"))), None)
                if topic2 is None:
                    continue
                out.append({"topic": topic2, "headline": title, "impact": "neutral",
                            "important": True})
            else:                                       # лента под приоритет: тема известна
                out.append({"topic": topic, "headline": title, "impact": "neutral",
                            "important": True})
    return out[:24]


__all__ = ["Signal", "AutoScanReport", "run_autoscan", "nash_competitors",
           "reactive_competitors", "live_external_provider", "real_competitor_firms"]
