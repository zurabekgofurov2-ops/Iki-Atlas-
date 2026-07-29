"""Граф-визуализация процесса в стиле Obsidian graph view (самодостаточный .html).

ТЗ 9: видимость логики частичная — решение / % уверенности / ключевой фактор на
каждый атомарный вывод чёрного ящика. «Атомарный вывод» — решение ОДНОГО агента
(ТЗ 5.1, 6.2), поэтому каждая точка на канвасе — агент, и НИЧЕГО кроме агентов
на канвасе нет (ни корневых узлов, ни хабов, ни подписей) — ровно как в
референсном graph view. Вся справочная информация — в плавающей панели слева и
выезжающей панели деталей по клику на точку.

Визуальный язык (соответствие референсу):
* точка — агент; цвет: кремово-белый = «да», лососёвый = «нет»;
* размер — степень связности узла в сети (хабы чуть крупнее);
* сеть — scale-free (preferential attachment): немногочисленные звёздные хабы,
  длинные цепочки-«усы», сквозные хорды через всё поле;
* рёбра смещены к парам агентов с ОДНОЙ причиной решения (ключевой фактор +
  да/нет) — так возникают мягкие сообщества без искусственных «островов»;
* небольшие обособленные «гроздья» на периферии — как orphan-кластеры
  референса.

Файл полностью самодостаточен (inline CSS/JS, без внешних ресурсов —
сознательно: ТЗ 10.2 требует гарантий уровня BAA/ZDR для банков и МФО, у
которых закрыт исходящий доступ к CDN) и удаляется через 48 часов вместе с
отчётом (ТЗ 8).

Граф показывает НЕСКОЛЬКО кадров одной и той же подвыборки агентов — по одному
на каждый проверенный сценарий (базовый / «а если» / гипотезы; Pipeline
собирает их в Report.agent_frames). Переключение кадра меняет решения агентов
и пересобирает рёбра — сеть на глазах перестраивается под новые условия.

Важное ограничение модели (engine-spec 8; algorithms/aggregate.py): агенты НЕ
взаимодействуют и не обмениваются сообщениями — каждый решает независимо через
один детерминированный движок. Рёбра графа не изображают коммуникацию, а
связывают агентов с одинаковой причиной решения; пояснение об этом — прямо в
интерфейсе («Методика»), чтобы визуализация не вводила институциональных
клиентов в заблуждение о том, как работает модель.
"""

from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..models import Report

# ==========================================================================
# Палитра
# ==========================================================================
# Факторные цвета — ТОЛЬКО для панели (чипы фильтра, waterfall-разбор агента).
# Канвас двухцветный, как в референсе.
FACTOR_META: Dict[str, Dict[str, str]] = {
    "price":   {"label": "Цена",               "hex": "4DE8D0"},
    "feat":    {"label": "Условия сделки",      "hex": "3DDC97"},
    "income":  {"label": "Доход",               "hex": "FCD34D"},
    "comply":  {"label": "Шариат-комплаенс",    "hex": "FB923C"},
    "afford":  {"label": "Доступность (DTI)",   "hex": "FB7185"},
    "risk":    {"label": "Риск",                "hex": "A78BFA"},
    "demo":    {"label": "Демография",          "hex": "38BDF8"},
    "base":    {"label": "Базовая склонность",  "hex": "94A3B8"},
}
_YES_HEX = "EBE7DC"   # кремово-белый — «да» (как светлые точки референса)
_NO_HEX = "E7A18C"    # лососёвый — «нет» (как тёплые точки референса)
_BG_RGB = [6, 8, 12]


def _factor_meta(term: str) -> Dict[str, str]:
    return FACTOR_META.get(term, FACTOR_META["base"])


def _trim(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def _radius(degree: int) -> float:
    """Размер точки от степени связности: хабы крупнее, но без гигантов."""
    d = min(degree, 26)
    return round(1.7 + (d ** 0.62) * 0.55, 2)


# ==========================================================================
# Scale-free сеть (preferential attachment со смещением к общей причине)
# ==========================================================================
def _build_network(states: List[Tuple[str, int]], ids: List[str],
                   rng: random.Random) -> Tuple[List[Dict[str, str]], List[int]]:
    """Сеть Барабаши–Альберт по агентам.

    states[i] — (key_term, decision) агента i; с вероятностью ~0.72 новая
    вершина цепляется внутри своей группы (та же причина + тот же ответ), иначе
    к любой — так возникают мягкие сообщества и сквозные хорды одновременно.
    Выбор цели взвешен по степени (рулетка): немногие вершины становятся
    звёздными хабами, большинство остаётся листьями цепочек — «усы» референса.
    """
    n = len(states)
    links: List[Dict[str, str]] = []
    degrees = [0] * n
    if n == 0:
        return links, degrees
    order = list(range(n))
    rng.shuffle(order)
    roulette_g: List[int] = []                       # глобальная рулетка
    roulette: Dict[Tuple[str, int], List[int]] = defaultdict(list)  # по группам

    def register(i: int) -> None:
        roulette_g.append(i)
        roulette[states[i]].append(i)

    def add_link(a: int, b: int) -> None:
        links.append({"source": ids[a], "target": ids[b], "kind": "net"})
        degrees[a] += 1
        degrees[b] += 1
        register(a)
        register(b)

    register(order[0])
    built = 1
    for i in order[1:]:
        m = 1
        if rng.random() < 0.50:
            m += 1
        if rng.random() < 0.16:
            m += 1
        targets: set = set()
        for _ in range(m):
            grp = roulette[states[i]]
            pool = grp if (rng.random() < 0.72 and grp) else roulette_g
            for _try in range(8):
                t = pool[rng.randrange(len(pool))]
                if t != i and t not in targets:
                    targets.add(t)
                    break
        if not targets:  # страховка связности
            t = roulette_g[rng.randrange(len(roulette_g))]
            if t != i:
                targets.add(t)
        for t in targets:
            add_link(i, t)
        register(i)
        built += 1
    return links, degrees


def _build_pods(pod_groups: List[List[str]],
                rng: random.Random) -> Tuple[List[Dict[str, str]], Dict[str, int]]:
    """Обособленные «гроздья» на периферии (orphan-кластеры референса):
    звезда вокруг центра + пара перемычек, без связи с основной паутиной."""
    links: List[Dict[str, str]] = []
    deg: Dict[str, int] = {}
    for grp in pod_groups:
        if len(grp) < 3:
            continue
        center = grp[0]
        deg.setdefault(center, 0)
        for leaf in grp[1:]:
            links.append({"source": leaf, "target": center, "kind": "pod"})
            deg[center] = deg.get(center, 0) + 1
            deg[leaf] = deg.get(leaf, 0) + 1
        extra = max(1, len(grp) // 6)
        for _ in range(extra):
            a, b = rng.sample(grp[1:], 2) if len(grp) > 3 else (None, None)
            if a and b:
                links.append({"source": a, "target": b, "kind": "pod"})
                deg[a] += 1
                deg[b] += 1
    return links, deg


# ==========================================================================
# Построение графа
# ==========================================================================
def build_graph(report: Report, trace: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Собрать данные графа. С agent_frames (Pipeline) — настоящие агенты по
    кадрам-сценариям; без них (Report собран напрямую, напр. в тестах) —
    декоративная сеть по агрегату, чтобы функция не падала."""
    g = _agent_graph(report) if report.agent_frames else _fallback_graph(report)
    g["termMeta"] = FACTOR_META
    g["yesHex"] = _YES_HEX
    g["noHex"] = _NO_HEX
    g["bgRgb"] = _BG_RGB
    return g


def _agent_graph(report: Report) -> Dict[str, Any]:
    frames_in = report.agent_frames
    n = len(frames_in[0]["agents"]) if frames_in else 0
    agent_ids = [f"a{i}" for i in range(n)]

    # -- обособленные «гроздья»: фиксированные агенты (одни и те же во всех
    # кадрах), ~6% выборки, по 7–20 штук --------------------------------------
    pod_rng = random.Random(7)
    pod_total = max(0, int(n * 0.06))
    pod_pool = pod_rng.sample(range(n), pod_total) if pod_total >= 7 else []
    pod_groups: List[List[str]] = []
    i = 0
    while i < len(pod_pool):
        size = pod_rng.randint(7, 20)
        chunk = pod_pool[i:i + size]
        if len(chunk) >= 3:
            pod_groups.append([agent_ids[j] for j in chunk])
        i += size
    pod_ids = {aid for grp in pod_groups for aid in grp}
    main_idx = [i for i in range(n) if agent_ids[i] not in pod_ids]

    # -- панель деталей --------------------------------------------------------
    detail: Dict[str, Any] = {
        "root": {
            "title": "Бизнес-решение", "decision_text": report.decision_text,
            "recommendation": report.recommendation, "summary": report.summary,
            "geo": report.geo, "tier": report.tier, "product": report.product_ref,
        }
    }
    profiles0 = frames_in[0]["agents"]
    for i, aid in enumerate(agent_ids):
        p = profiles0[i]
        detail[aid] = {
            "profile": {
                "age": p["age"], "income": p["income"], "region": p["region"],
                "married": p["married"], "children": p["children"],
                "religion": p["religion"], "profession": p["profession"],
                "business_owner": p["business_owner"], "observance": p["observance"],
            },
            "byFrame": [],
        }

    # -- кадры ------------------------------------------------------------------
    frames_out: List[Dict[str, Any]] = []
    for f_idx, fr in enumerate(frames_in):
        fr_agents = fr["agents"]
        rng = random.Random(100 + f_idx)

        states_main = [(fr_agents[i].get("term") or "base", fr_agents[i]["dec"])
                       for i in main_idx]
        ids_main = [agent_ids[i] for i in main_idx]
        net_links, net_deg = _build_network(states_main, ids_main, rng)
        pod_links, pod_deg = _build_pods(pod_groups, rng)

        deg_by_id: Dict[str, int] = dict(pod_deg)
        for pos, i in enumerate(main_idx):
            deg_by_id[agent_ids[i]] = net_deg[pos]

        term_counts: Counter = Counter()
        yes_n = 0
        agent_state: Dict[str, Any] = {}
        for i, a in enumerate(fr_agents):
            aid = agent_ids[i]
            term = a.get("term") or "base"
            term_counts[term] += 1
            if a["dec"]:
                yes_n += 1
            agent_state[aid] = {"term": term, "dec": a["dec"],
                                "r": _radius(deg_by_id.get(aid, 0))}
            detail[aid]["byFrame"].append({
                "decision": a["dec"], "confidence": a["conf"], "factor": a["factor"],
                "V": a["V"], "contrib": a["contrib"],
            })

        legend = [{"term": t, "count": c, "share": c / n}
                  for t, c in term_counts.most_common()]
        frames_out.append({
            "label": fr["label"],
            "agentState": agent_state,
            "links": net_links + pod_links,
            "legend": legend,
            "stats": {"yes": yes_n, "no": n - yes_n,
                      "yes_share": (yes_n / n) if n else 0.0},
        })

    return {"agentIds": agent_ids, "frames": frames_out, "detail": detail, "n": n}


def _fallback_graph(report: Report) -> Dict[str, Any]:
    """Декоративная сеть по агрегату — для Report без agent_frames (собран не
    через Pipeline, например в модульных тестах lifecycle). Точки без
    поагентных карточек; клик показывает сводку решения."""
    rng = random.Random(2)
    n = 220
    yes_rate = report.aggregates[0].yes_rate if report.aggregates else 0.5
    ids = [f"a{i}" for i in range(n)]
    states = [("base", 1 if rng.random() < yes_rate else 0) for _ in range(n)]
    links, degrees = _build_network(states, ids, rng)
    agent_state = {ids[i]: {"term": "base", "dec": states[i][1],
                            "r": _radius(degrees[i])} for i in range(n)}
    yes_n = sum(1 for s in states if s[1])
    detail = {"root": {
        "title": "Бизнес-решение", "decision_text": report.decision_text,
        "recommendation": report.recommendation, "summary": report.summary,
        "geo": report.geo, "tier": report.tier, "product": report.product_ref,
    }}
    frame = {"label": "Итог", "agentState": agent_state, "links": links,
             "legend": [], "stats": {"yes": yes_n, "no": n - yes_n,
                                      "yes_share": yes_n / n}}
    return {"agentIds": ids, "frames": [frame], "detail": detail, "n": 0}


def _esc(s: Any) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ==========================================================================
# Шаблон страницы
# ==========================================================================
_STYLE = r"""
:root{
  --ink:#06080c; --ink2:#0c1118; --ink3:#141a24;
  --hair:rgba(148,163,184,.13); --text:#e7edf5; --dim:#8592a6; --faint:#566070;
  --accent:#e7a18c;
  --font-ui:-apple-system,"Segoe UI Variable","Segoe UI",ui-sans-serif,Roboto,Helvetica,Arial,sans-serif;
  --font-mono:ui-monospace,"Cascadia Mono","Cascadia Code",Consolas,"SF Mono","Roboto Mono",monospace;
}
*{box-sizing:border-box;}
html,body{margin:0;height:100%;background:var(--ink);color:var(--text);
  font-family:var(--font-ui);overflow:hidden;}
#app{position:relative;height:100vh;}
#topbar{position:absolute;top:0;left:0;right:0;height:36px;display:flex;
  align-items:center;padding:0 14px;z-index:6;
  background:linear-gradient(rgba(6,8,12,.85),rgba(6,8,12,0));pointer-events:none;}
#topbar>*{pointer-events:auto;}
#topbar .mark{font-weight:700;font-size:13px;letter-spacing:.02em;white-space:nowrap;}
#topbar .mark b{color:var(--accent);}
#topbar .decision{flex:1;text-align:center;color:var(--dim);font-size:12px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:0 12px;}
#topbar .rid{font-family:var(--font-mono);font-size:10.5px;color:var(--faint);white-space:nowrap;}
#stage{position:absolute;inset:0;}
canvas{display:block;width:100%;height:100%;cursor:grab;}
#tip{position:absolute;pointer-events:none;background:rgba(12,17,24,.94);
  border:1px solid var(--hair);border-radius:6px;padding:5px 9px;font-size:11.5px;
  max-width:280px;display:none;z-index:8;font-family:var(--font-mono);}

/* -- плавающая панель управления слева-сверху (как в референсе) -------- */
#ctrl{position:absolute;top:46px;left:12px;width:236px;z-index:6;
  background:rgba(12,17,24,.88);border:1px solid var(--hair);border-radius:9px;
  backdrop-filter:blur(6px);max-height:calc(100vh - 60px);overflow-y:auto;}
#ctrl details{border-bottom:1px solid var(--hair);}
#ctrl details:last-child{border-bottom:none;}
#ctrl summary{list-style:none;cursor:pointer;padding:8px 12px;font-size:12px;
  color:var(--text);display:flex;align-items:center;gap:7px;user-select:none;}
#ctrl summary::-webkit-details-marker{display:none;}
#ctrl summary .tri{width:0;height:0;border-left:4px solid var(--faint);
  border-top:3.5px solid transparent;border-bottom:3.5px solid transparent;
  transition:transform .15s ease;flex:none;}
#ctrl details[open] summary .tri{transform:rotate(90deg);}
#ctrl .sec{padding:2px 12px 11px;}
#scenarioRow{display:flex;align-items:center;gap:5px;}
.sbtn{width:22px;height:22px;border-radius:6px;border:1px solid transparent;background:none;
  color:var(--dim);cursor:pointer;display:flex;align-items:center;justify-content:center;
  font-size:11px;padding:0;flex:none;}
.sbtn:hover{background:var(--ink3);color:var(--text);}
.sbtn:focus-visible{outline:2px solid var(--accent);outline-offset:1px;}
.sbtn.playing{color:var(--accent);}
#scenarioLabel{font-size:11.5px;color:var(--text);line-height:1.45;margin-top:7px;}
#scenarioDots{display:flex;gap:4px;margin-top:7px;}
#scenarioDots .dot{width:14px;height:4px;border-radius:2px;border:none;background:var(--ink3);
  cursor:pointer;padding:0;}
#scenarioDots .dot.active{background:var(--accent);}
#scenarioDots .dot:focus-visible{outline:2px solid var(--accent);outline-offset:1px;}
#statsline{font-size:11px;color:var(--dim);margin-top:8px;font-family:var(--font-mono);}
#statsline .y{color:#ebe7dc;} #statsline .n{color:var(--accent);}
#scenarioUpsell{font-size:10.5px;color:var(--faint);line-height:1.5;margin-top:6px;}
.filter-row{display:flex;gap:5px;}
.fbtn{flex:1;padding:5px 0;border-radius:6px;border:1px solid var(--hair);background:none;
  color:var(--dim);font-size:11px;cursor:pointer;font-family:var(--font-ui);}
.fbtn.active{background:var(--ink3);color:var(--text);}
.fbtn:focus-visible{outline:2px solid var(--accent);outline-offset:1px;}
#legend{display:flex;flex-direction:column;gap:2px;margin-top:8px;}
.swatch{display:flex;align-items:center;gap:7px;padding:4px 5px;border-radius:6px;
  border:1px solid transparent;background:none;cursor:pointer;text-align:left;width:100%;
  font-family:var(--font-ui);}
.swatch:hover{background:var(--ink3);}
.swatch.active{border-color:var(--sw);background:var(--ink3);}
.swatch:focus-visible{outline:2px solid var(--accent);outline-offset:1px;}
.swatch i{width:8px;height:8px;border-radius:50%;background:var(--sw);flex:none;}
.swatch span{font-size:11.5px;color:var(--text);flex:1;}
.swatch em{font-family:var(--font-mono);font-style:normal;font-size:10.5px;color:var(--faint);}
.keyrow{display:flex;align-items:center;gap:7px;font-size:11.5px;color:var(--dim);
  padding:2px 0;}
.keyrow i{width:8px;height:8px;border-radius:50%;flex:none;}
.ctlrow{display:flex;gap:6px;margin-top:2px;}
.cbtn{flex:1;display:flex;align-items:center;justify-content:center;gap:6px;
  padding:6px 0;border-radius:6px;border:1px solid var(--hair);background:none;
  color:var(--dim);font-size:11px;cursor:pointer;font-family:var(--font-ui);}
.cbtn:hover{background:var(--ink3);color:var(--text);}
.cbtn:focus-visible{outline:2px solid var(--accent);outline-offset:1px;}
.method{font-size:10.5px;color:var(--faint);line-height:1.55;}

/* -- выезжающая панель деталей -------------------------------------------- */
#drawer{position:absolute;top:0;right:0;bottom:0;width:330px;z-index:7;
  background:rgba(12,17,24,.93);border-left:1px solid var(--hair);
  backdrop-filter:blur(6px);transform:translateX(100%);transition:transform .22s ease;
  display:flex;flex-direction:column;}
#drawer.open{transform:translateX(0);}
#drawerHead{flex:none;display:flex;align-items:center;justify-content:space-between;
  padding:10px 14px;border-bottom:1px solid var(--hair);}
#drawerHead .t{font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:var(--faint);}
#drawerClose{width:24px;height:24px;border-radius:6px;border:none;background:none;
  color:var(--dim);cursor:pointer;font-size:14px;line-height:1;}
#drawerClose:hover{background:var(--ink3);color:var(--text);}
#drawerBody{flex:1;overflow-y:auto;padding:14px;}
.kicker{font-size:10.5px;text-transform:uppercase;letter-spacing:.08em;color:var(--faint);
  margin:13px 0 6px;}
.kicker:first-child{margin-top:0;}
.decision-text{font-size:13.5px;line-height:1.5;}
.rec{border-left:2px solid var(--accent);padding:8px 12px;background:rgba(231,161,140,.08);
  border-radius:0 6px 6px 0;font-size:12.5px;line-height:1.5;margin:10px 0;}
.summary{font-size:12px;line-height:1.6;color:var(--dim);}
.divider{height:1px;background:var(--hair);margin:12px 0;}
.agent-line{font-size:12.5px;line-height:1.55;}
.agent-line.muted{color:var(--dim);}
.decision-line{font-size:13.5px;font-weight:600;}
.decision-line .conf{font-family:var(--font-mono);font-weight:400;color:var(--dim);
  font-size:11.5px;margin-left:6px;}
.factor-line{font-size:12px;color:var(--dim);margin-top:3px;}
.tag{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11px;font-weight:600;}
.tag.yes{background:rgba(235,231,220,.16);color:#ebe7dc;}
.tag.no{background:rgba(231,161,140,.2);color:#e7a18c;}
.waterfall{margin-top:8px;}
.wf-row{display:grid;grid-template-columns:76px 1fr 44px;align-items:center;gap:8px;
  margin:3px 0;font-size:10.5px;}
.wf-label{color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.wf-track{height:5px;background:var(--ink3);border-radius:3px;overflow:hidden;}
.wf-fill{display:block;height:100%;border-radius:3px;}
.wf-val{font-family:var(--font-mono);text-align:right;color:var(--dim);}
table.params{width:100%;border-collapse:collapse;font-size:11.5px;margin-top:6px;}
table.params td{padding:4px 0;border-bottom:1px solid var(--hair);}
table.params td:first-child{color:var(--faint);}
table.params td:last-child{text-align:right;font-family:var(--font-mono);}
.foot-note{font-size:10.5px;color:var(--faint);line-height:1.6;margin-top:14px;}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);
  white-space:nowrap;}
@media (max-width:760px){
  #ctrl{width:calc(100vw - 24px);max-height:44vh;}
  #drawer{width:100vw;}
  #topbar .decision{display:none;}
}
@media (prefers-reduced-motion: reduce){ *{transition:none !important;} }
"""

_ICON_FIT = ('<svg width="13" height="13" viewBox="0 0 24 24" fill="none" '
             'stroke="currentColor" stroke-width="1.8" stroke-linecap="round">'
             '<path d="M4 9V5a1 1 0 0 1 1-1h4M20 9V5a1 1 0 0 0-1-1h-4'
             'M4 15v4a1 1 0 0 0 1 1h4M20 15v4a1 1 0 0 1-1 1h-4"/></svg>')
_ICON_INFO = ('<svg width="13" height="13" viewBox="0 0 24 24" fill="none" '
              'stroke="currentColor" stroke-width="1.8" stroke-linecap="round">'
              '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.01"/></svg>')
_ICON_PLAY = ('<svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor">'
              '<path d="M6 4l15 8-15 8z"/></svg>')
_ICON_PAUSE = ('<svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor">'
               '<rect x="5" y="4" width="5" height="16"/><rect x="14" y="4" width="5" height="16"/>'
               '</svg>')

_SCRIPT = r"""
const DATA = __GRAPH__;
const $ = s => document.querySelector(s);
const esc = s => String(s==null?'':s).replace(/[&<>]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const fmtN = n => Number(n||0).toLocaleString('ru');
const REDUCE = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const ICON_PLAY = __ICON_PLAY__, ICON_PAUSE = __ICON_PAUSE__;

function metaFor(term){ return DATA.termMeta[term] || DATA.termMeta.base; }
function hexToRgb(hex){ const v=parseInt(hex,16); return [(v>>16)&255,(v>>8)&255,v&255]; }
const YES_RGB = hexToRgb(DATA.yesHex), NO_RGB = hexToRgb(DATA.noHex);

// -- узлы: ТОЛЬКО агенты (референс не содержит структурных узлов) -----------
let N = [], byId = {}, L = [], ADJ = new Map();
let currentFrameIdx = 0;

function initGraph(){
  N = DATA.agentIds.map(id => ({id, kind:'agent', x:0,y:0,vx:0,vy:0,
                                r:2, dec:1, term:'base', prevRgb:null}));
  byId = {};
  for(const n of N) byId[n.id] = n;
}
function scatterInitial(){
  const R0 = 60 + Math.sqrt(N.length) * 10;
  for(const n of N){
    const ang = Math.random()*Math.PI*2, rad = Math.sqrt(Math.random())*R0;
    n.x = W/2 + Math.cos(ang)*rad;
    n.y = H/2 + Math.sin(ang)*rad;
    n.vx = 0; n.vy = 0;
  }
}
function rebuildLinksAndAdj(frameIdx){
  const fd = DATA.frames[frameIdx];
  L = fd.links.map(l => ({source:l.source, target:l.target, kind:l.kind,
                          s:byId[l.source], t:byId[l.target]}));
  ADJ = new Map();
  for(const l of L){
    if(!l.s || !l.t) continue;
    if(!ADJ.has(l.source)) ADJ.set(l.source, new Set());
    if(!ADJ.has(l.target)) ADJ.set(l.target, new Set());
    ADJ.get(l.source).add(l.target);
    ADJ.get(l.target).add(l.source);
  }
  for(const n of N){
    const s = ADJ.get(n.id);
    n.deg = s ? s.size : 0;
  }
  // d3-подобные параметры пружин: сила нормирована по меньшей степени (хабы
  // не «разрывает»), смещение — узел с большей степенью двигается меньше.
  for(const l of L){
    if(!l.s || !l.t){ l.strength = 0; l.bias = 0.5; continue; }
    const ds = Math.max(1, l.s.deg), dt = Math.max(1, l.t.deg);
    l.strength = 1 / Math.min(ds, dt);
    l.bias = ds / (ds + dt);
  }
}

// -- физика: Barnes-Hut отталкивание + d3-подобные пружины + слабый центр --
// Прежняя версия считала отталкивание только в радиусе ~50px (сетка ячеек):
// вместе со слабыми пружинами это упаковывало узлы в кристаллическую решётку,
// на которую связи никак не влияли. Здесь отталкивание дальнодействующее
// (квадродерево, как в d3-force/Obsidian), пружины сильные и нормированы по
// степени узла — раскладку формируют СВЯЗИ: цепочки стягиваются в «усы»,
// хабы собирают звёзды, несвязанные гроздья отталкиваются на периферию.
const FRICTION = 0.6, MAXV = 42, CENTER_K = 0.04, REPULSE_K = 46, THETA2 = 0.81;
const REST = {net:34, pod:18};
const EDGE_BASE = {net:0.28, pod:0.34};
let settled = false, frame = 0;
const MAX_FRAMES = 320;
// Явное охлаждение (как в d3-force): гарантирует статичную раскладку к
// MAX_FRAMES — иначе силы держат систему в «кипящем» равновесии бесконечно.
let alpha = 1;
const ALPHA_MIN = 0.008;
const ALPHA_DECAY = 1 - Math.pow(ALPHA_MIN, 1 / MAX_FRAMES);
let autoFitPending = true, userAdjusted = false;

function reheatSim(strength){
  alpha = Math.max(alpha, strength);
  settled = false;
  frame = 0;
}

function buildQuad(){
  let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
  for(const n of N){
    if(n.x<minX)minX=n.x; if(n.x>maxX)maxX=n.x;
    if(n.y<minY)minY=n.y; if(n.y>maxY)maxY=n.y;
  }
  if(!isFinite(minX)) return null;
  const size = Math.max(maxX-minX, maxY-minY) + 1e-6;
  const root = {x:minX, y:minY, s:size, mass:0, mx:0, my:0, children:null, nodes:[]};
  for(const n of N) qInsert(root, n, 0);
  return root;
}
function qInsert(c, n, depth){
  c.mass++; c.mx += n.x; c.my += n.y;
  if(c.children){ qChild(c, n, depth); return; }
  c.nodes.push(n);
  if(c.nodes.length > 4 && depth < 18){
    const old = c.nodes;
    c.nodes = null;
    c.children = [null,null,null,null];
    for(const o of old) qChild(c, o, depth);
  }
}
function qChild(c, n, depth){
  const hs = c.s/2;
  const ix = n.x >= c.x+hs ? 1 : 0, iy = n.y >= c.y+hs ? 1 : 0, q = iy*2+ix;
  let ch = c.children[q];
  if(!ch) ch = c.children[q] = {x:c.x+ix*hs, y:c.y+iy*hs, s:hs, mass:0, mx:0, my:0,
                                children:null, nodes:[]};
  qInsert(ch, n, depth+1);
}
const _stack = [];
function applyRepulsion(){
  const root = buildQuad();
  if(!root) return;
  for(const n of N){
    _stack.length = 0;
    _stack.push(root);
    while(_stack.length){
      const c = _stack.pop();
      if(!c || !c.mass) continue;
      if(c.children){
        const cx = c.mx/c.mass, cy = c.my/c.mass;
        const dx = cx-n.x, dy = cy-n.y;
        let d2 = dx*dx+dy*dy;
        if(c.s*c.s < THETA2*d2){
          if(d2<4) d2=4;
          const w = REPULSE_K*alpha*c.mass/d2;
          n.vx -= dx*w; n.vy -= dy*w;
        } else {
          _stack.push(c.children[0], c.children[1], c.children[2], c.children[3]);
        }
      } else {
        for(const o of c.nodes){
          if(o===n) continue;
          let dx=o.x-n.x, dy=o.y-n.y, d2=dx*dx+dy*dy;
          if(d2<1e-6){ dx=(Math.random()-.5)*1e-3; dy=(Math.random()-.5)*1e-3; d2=dx*dx+dy*dy; }
          if(d2<4) d2=4;
          const w = REPULSE_K*alpha/d2;
          n.vx -= dx*w; n.vy -= dy*w;
        }
      }
    }
  }
}
function applyLinks(){
  for(const l of L){
    const a=l.s, b=l.t; if(!a||!b) continue;
    let dx=(b.x+b.vx)-(a.x+a.vx), dy=(b.y+b.vy)-(a.y+a.vy);
    let d=Math.sqrt(dx*dx+dy*dy);
    if(d<1e-6){ dx=(Math.random()-.5)*1e-3; dy=(Math.random()-.5)*1e-3; d=Math.hypot(dx,dy); }
    const rest = REST[l.kind]||34;
    const w = (d-rest)/d*alpha*l.strength;
    b.vx -= dx*w*l.bias;      b.vy -= dy*w*l.bias;
    a.vx += dx*w*(1-l.bias);  a.vy += dy*w*(1-l.bias);
  }
}
function tick(){
  applyRepulsion();
  applyLinks();
  for(const n of N){
    n.vx += (W/2-n.x)*CENTER_K*alpha;
    n.vy += (H/2-n.y)*CENTER_K*alpha;
  }
  for(const n of N){
    n.vx *= FRICTION; n.vy *= FRICTION;
    const sp = Math.hypot(n.vx,n.vy);
    if(sp>MAXV){ n.vx*=MAXV/sp; n.vy*=MAXV/sp; }
    if(n!==drag){ n.x+=n.vx; n.y+=n.vy; }
  }
  alpha += (ALPHA_MIN - alpha) * ALPHA_DECAY;
  frame++;
}
function kineticEnergy(){
  let s=0; for(const n of N) s += n.vx*n.vx+n.vy*n.vy;
  return s / Math.max(N.length,1);
}

// -- цвет: два тона (кремовый «да» / лососёвый «нет»), плавный фейд ----------
const COLOR_FADE_FRAMES = 55;
let fadeStartFrame = -9999;
function baseRgbFor(n){ return n.dec ? YES_RGB : NO_RGB; }
function colorFor(n, alphaC){
  const base = baseRgbFor(n);
  let rgb = base;
  if(n.prevRgb){
    if(frame - fadeStartFrame < COLOR_FADE_FRAMES){
      const t = Math.max(0, Math.min(1, (frame-fadeStartFrame)/COLOR_FADE_FRAMES));
      rgb = [n.prevRgb[0]+(base[0]-n.prevRgb[0])*t,
             n.prevRgb[1]+(base[1]-n.prevRgb[1])*t,
             n.prevRgb[2]+(base[2]-n.prevRgb[2])*t];
    } else n.prevRgb = null;
  }
  return `rgba(${rgb[0]|0},${rgb[1]|0},${rgb[2]|0},${alphaC})`;
}

// -- фильтр / выделение -------------------------------------------------------
let filter = {term:null, dec:''};
let hover=null, selected=null, hoverSetIds=null;
function computeActiveSet(){
  const activeId = (hover&&hover.id) || (selected&&selected.id) || null;
  hoverSetIds = activeId ? new Set([activeId, ...(ADJ.get(activeId)||[])]) : null;
}
function nodeAlpha(n){
  let a=0.94;
  if(filter.term && n.term!==filter.term) a*=0.07;
  if(filter.dec!=='' && String(n.dec)!==filter.dec) a*=0.07;
  if(hoverSetIds){ a *= hoverSetIds.has(n.id) ? 1.06 : 0.16; }
  return Math.min(a,1);
}

// -- рендер ---------------------------------------------------------------------
let cv, ctx, tip, W, H, DPR, view={x:0,y:0,z:1}, bgGrad=null, drag=null, pan=null, downPos=null;
let ambientBlobs = [];
let needsRedraw = true;
// Широкая форма (как референс): анизотропная растяжка на уровне рендера —
// изотропные силы всегда дают круг, поэтому асимметрия задаётся тут.
const STRETCH_X = 1.28, STRETCH_Y = 0.90;

function resize(){
  const r = $('#stage').getBoundingClientRect();
  W = Math.max(r.width,1); H = Math.max(r.height,1);
  cv.width = W*DPR; cv.height = H*DPR;
  ctx.setTransform(DPR,0,0,DPR,0,0);
  bgGrad = ctx.createRadialGradient(W/2,H/2,0, W/2,H/2, Math.max(W,H)*0.85);
  bgGrad.addColorStop(0, '#0a0f16');
  bgGrad.addColorStop(1, '#06080c');
  // Атмосферные пятна фиксированы в экранных координатах — мягкая подсветка
  // «за окном», как в референсе; данных не кодируют.
  ambientBlobs = [
    {x:W*0.30, y:H*0.34, r:Math.max(W,H)*0.34, rgb:[46,86,84],  a:0.10},
    {x:W*0.72, y:H*0.42, r:Math.max(W,H)*0.30, rgb:[88,70,58],  a:0.08},
    {x:W*0.52, y:H*0.80, r:Math.max(W,H)*0.28, rgb:[52,64,88],  a:0.08},
  ];
  needsRedraw = true;
}
function toWorld(px,py){ return {x:(px-view.x)/(view.z*STRETCH_X), y:(py-view.y)/(view.z*STRETCH_Y)}; }
function pick(px,py){
  const p = toWorld(px,py);
  let best=null, bd=Infinity;
  for(const n of N){
    const dx=n.x-p.x, dy=n.y-p.y, d2=dx*dx+dy*dy, rr=n.r+3.5;
    if(d2<rr*rr && d2<bd){ bd=d2; best=n; }
  }
  return best;
}

function draw(){
  ctx.save();
  ctx.setTransform(DPR,0,0,DPR,0,0);
  ctx.fillStyle = bgGrad || '#06080c';
  ctx.fillRect(0,0,W,H);
  for(const b of ambientBlobs){
    const g = ctx.createRadialGradient(b.x,b.y,0,b.x,b.y,b.r);
    g.addColorStop(0, `rgba(${b.rgb[0]},${b.rgb[1]},${b.rgb[2]},${b.a})`);
    g.addColorStop(1, `rgba(${b.rgb[0]},${b.rgb[1]},${b.rgb[2]},0)`);
    ctx.fillStyle = g;
    ctx.beginPath(); ctx.arc(b.x,b.y,b.r,0,Math.PI*2); ctx.fill();
  }
  ctx.translate(view.x, view.y);
  ctx.scale(view.z*STRETCH_X, view.z*STRETCH_Y);

  // рёбра — тонкие серо-стальные; толщина постоянна В ЭКРАННЫХ пикселях
  // (иначе при отдалении линии сжимаются до долей пикселя и «исчезают»)
  ctx.lineWidth = 0.8/(view.z*((STRETCH_X+STRETCH_Y)/2));
  for(const l of L){
    if(!l.s||!l.t) continue;
    let al = Math.min(nodeAlpha(l.s), nodeAlpha(l.t)) * (EDGE_BASE[l.kind]||0.28);
    let cl = '176,192,216';
    if(hoverSetIds && hoverSetIds.has(l.s.id) && hoverSetIds.has(l.t.id)){
      al = Math.min(al*2.6, 0.8); cl = '210,224,242';
    }
    if(al<=0.008) continue;
    ctx.strokeStyle = `rgba(${cl},${al})`;
    ctx.beginPath(); ctx.moveTo(l.s.x,l.s.y); ctx.lineTo(l.t.x,l.t.y); ctx.stroke();
  }

  // точки: мягкое гало + ядро — светящиеся точки референса
  for(const n of N){
    const al = nodeAlpha(n);
    if(al<=0.01) continue;
    ctx.fillStyle = colorFor(n, al*0.16);
    ctx.beginPath(); ctx.arc(n.x,n.y,n.r*2.5,0,Math.PI*2); ctx.fill();
  }
  for(const n of N){
    const al = nodeAlpha(n);
    if(al<=0.01) continue;
    ctx.fillStyle = colorFor(n, al);
    ctx.beginPath(); ctx.arc(n.x,n.y,n.r,0,Math.PI*2); ctx.fill();
  }
  // кольцо вокруг активного узла
  const focus = hover || selected;
  if(focus){
    ctx.strokeStyle = 'rgba(235,231,220,.8)';
    ctx.lineWidth = 1.1;
    ctx.beginPath(); ctx.arc(focus.x,focus.y,focus.r+3.2,0,Math.PI*2); ctx.stroke();
  }
  ctx.restore();
}

function loop(){
  let moved = false;
  if(!settled){
    tick(); moved = true;
    if(frame>=MAX_FRAMES || alpha<=ALPHA_MIN*1.05){
      settled = true;
      if(autoFitPending && !userAdjusted) fitView();
      autoFitPending = false;
    }
  }
  if(moved || needsRedraw){ draw(); needsRedraw = false; }
  requestAnimationFrame(loop);
}

function fitView(){
  let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
  for(const n of N){
    minX=Math.min(minX,n.x-n.r); maxX=Math.max(maxX,n.x+n.r);
    minY=Math.min(minY,n.y-n.r); maxY=Math.max(maxY,n.y+n.r);
  }
  const bw=Math.max(maxX-minX,1), bh=Math.max(maxY-minY,1);
  const scale = Math.max(0.05, Math.min(Math.min(W/(bw*STRETCH_X), H/(bh*STRETCH_Y))*0.90, 4));
  view.z = scale;
  view.x = W/2 - (minX+bw/2)*scale*STRETCH_X;
  view.y = H/2 - (minY+bh/2)*scale*STRETCH_Y;
  needsRedraw = true;
}

// -- смена сценария (кадра) -----------------------------------------------------
function applyFrame(newIdx, opts){
  opts = opts || {};
  const initial = !!opts.initial;
  if(!initial){ for(const n of N) n.prevRgb = baseRgbFor(n); }
  currentFrameIdx = newIdx;
  const fd = DATA.frames[newIdx];
  for(const n of N){
    const st = fd.agentState[n.id];
    if(st){ n.term = st.term; n.dec = st.dec; n.r = st.r; }
  }
  rebuildLinksAndAdj(newIdx);
  if(!initial) reheatSim(1.0);
  autoFitPending = true;
  userAdjusted = false;
  fadeStartFrame = frame;
  renderLegend(fd.legend);
  updateScenarioUI();
  if(selected) showDetail(selected);
  computeActiveSet();
  needsRedraw = true;
}

// -- панель деталей ---------------------------------------------------------------
function renderRoot(){
  const d = DATA.detail.root || {};
  return `<div class="kicker">Бизнес-решение</div>
    <div class="decision-text">${esc(d.decision_text)}</div>
    <div class="rec">${esc(d.recommendation)}</div>
    <div class="summary">${esc(d.summary)}</div>
    <div class="kicker">Параметры</div>
    <table class="params">__PARAMS_JS__</table>
    <div class="foot-note">Каждая точка — синтетический агент; решение
    детерминировано, без LLM (ТЗ 1.1). Кремовые точки — «да», лососёвые —
    «нет»; размер — число связей. Рёбра соединяют агентов с одной причиной
    решения, а не изображают обмен сообщениями: движок считает каждого агента
    независимо (ТЗ 5.1). Отчёт и граф физически удаляются через 48 часов
    (ТЗ 8).</div>`;
}
function renderAgent(node){
  const d = DATA.detail[node.id];
  if(!d || !d.byFrame || !d.byFrame[currentFrameIdx]) return renderRoot();
  const p = d.profile, info = d.byFrame[currentFrameIdx];
  const decTag = info.decision ? '<span class="tag yes">да</span>' : '<span class="tag no">нет</span>';
  const relLine = p.religion==='muslim'
    ? `мусульманин · наблюдательность ${Math.round(p.observance*100)}%`
    : esc(p.religion);
  const order = ['base','price','income','risk','afford','demo','comply','feat'];
  const maxAbs = Math.max(0.001, ...order.filter(k=>k in info.contrib).map(k=>Math.abs(info.contrib[k])));
  const rows = order.filter(k=>k in info.contrib).map(k=>{
    const v = info.contrib[k], meta = metaFor(k), w = Math.min(100, Math.abs(v)/maxAbs*100);
    return `<div class="wf-row">
      <span class="wf-label">${esc(meta.label)}</span>
      <span class="wf-track"><span class="wf-fill" style="width:${w}%;background:#${meta.hex}"></span></span>
      <span class="wf-val">${v>=0?'+':''}${v.toFixed(2)}</span>
    </div>`;
  }).join('');
  return `<div class="kicker">Агент выборки · связей: ${(ADJ.get(node.id)||new Set()).size}</div>
    <div class="agent-line">${p.age} лет · ${esc(p.region)} · ${esc(p.profession)}${p.business_owner?' · предприниматель':''}</div>
    <div class="agent-line muted">${p.married?'в браке':'не в браке'}, детей: ${p.children} · ${relLine}</div>
    <div class="agent-line muted">доход ${fmtN(p.income)} сум/мес</div>
    <div class="divider"></div>
    <div class="decision-line">${decTag}<span class="conf">увер. ${Math.round(info.confidence*100)}%</span></div>
    <div class="factor-line">ключевой фактор: <b>${esc(info.factor)}</b></div>
    <div class="kicker">Разбор индекса полезности V = ${info.V.toFixed(2)}</div>
    <div class="waterfall">${rows}</div>`;
}
function showDetail(node){
  $('#drawerBody').innerHTML = (node && node.kind==='agent') ? renderAgent(node) : renderRoot();
}
function openDrawer(){ $('#drawer').classList.add('open'); }
function closeDrawer(){ $('#drawer').classList.remove('open'); }
function select(n){
  selected = n;
  if(n){ showDetail(n); openDrawer(); }
  else closeDrawer();
  computeActiveSet();
  needsRedraw = true;
}
function tooltipText(n){
  const d = DATA.detail[n.id];
  if(d && d.byFrame && d.byFrame[currentFrameIdx]){
    const info = d.byFrame[currentFrameIdx];
    return `${d.profile.age} лет · ${d.profile.region} · ${n.dec?'да':'нет'} (${Math.round(info.confidence*100)}%)`;
  }
  return n.dec ? 'агент · «да»' : 'агент · «нет»';
}
function setHover(n, px, py){
  hover = n;
  computeActiveSet();
  if(n){
    tip.style.display='block';
    tip.style.left=(px+16)+'px'; tip.style.top=(py+14)+'px';
    tip.textContent = tooltipText(n);
  } else tip.style.display='none';
  needsRedraw = true;
}

// -- легенда факторов (панель, не канвас) ------------------------------------------
function renderLegend(legendArr){
  const el = $('#legend');
  if(!legendArr || !legendArr.length){
    el.innerHTML = '<div class="method">Поагентные данные недоступны для этого отчёта.</div>';
    return;
  }
  el.innerHTML = legendArr.map(item=>{
    const meta = metaFor(item.term);
    const active = filter.term===item.term ? 'active' : '';
    return `<button class="swatch ${active}" data-term="${item.term}" style="--sw:#${meta.hex}">
      <i></i><span>${esc(meta.label)}</span><em>${Math.round(item.share*100)}%</em>
    </button>`;
  }).join('');
  el.querySelectorAll('.swatch').forEach(btn=>{
    btn.addEventListener('click', ()=>{
      const t = btn.dataset.term;
      filter.term = (filter.term===t) ? null : t;
      el.querySelectorAll('.swatch').forEach(b=>b.classList.toggle('active', b.dataset.term===filter.term));
      needsRedraw = true;
    });
  });
}

// -- сценарии -----------------------------------------------------------------------
let playTimer = null;
function updateScenarioUI(){
  const fd = DATA.frames[currentFrameIdx];
  $('#scenarioLabel').textContent = fd.label;
  $('#scenarioDots').querySelectorAll('.dot').forEach((d,i)=>d.classList.toggle('active', i===currentFrameIdx));
  const st = fd.stats || {};
  const fullN = DATA.full_n || DATA.agentIds.length;
  const shown = DATA.agentIds.length;
  const note = fullN > shown
    ? ` · <span style="opacity:.6">на графе — репрезентативная выборка ${fmtN(shown)} точек</span>`
    : '';
  $('#statsline').innerHTML =
    `<span class="y">● да ${Math.round((st.yes_share||0)*100)}%</span> · ` +
    `<span class="n">● нет ${100-Math.round((st.yes_share||0)*100)}%</span> · ` +
    `${fmtN(fullN)} агентов${note}`;
}
function togglePlay(){
  const btn = $('#scenarioPlay');
  if(playTimer){
    clearInterval(playTimer); playTimer=null;
    btn.classList.remove('playing'); btn.innerHTML = ICON_PLAY;
  } else {
    btn.classList.add('playing'); btn.innerHTML = ICON_PAUSE;
    playTimer = setInterval(()=>{ applyFrame((currentFrameIdx+1)%DATA.frames.length); }, 4500);
  }
}
function setupScenarioUI(){
  $('#scenarioDots').innerHTML = DATA.frames.map((f,i)=>
    `<button class="dot" data-i="${i}" title="${esc(f.label)}" aria-label="${esc(f.label)}"></button>`
  ).join('');
  if(DATA.frames.length <= 1){
    $('#scenarioPrev').style.display='none';
    $('#scenarioNext').style.display='none';
    $('#scenarioPlay').style.display='none';
    $('#scenarioUpsell').style.display='block';
    return;
  }
  $('#scenarioPrev').addEventListener('click', ()=>{
    if(playTimer) togglePlay();
    applyFrame((currentFrameIdx-1+DATA.frames.length)%DATA.frames.length);
  });
  $('#scenarioNext').addEventListener('click', ()=>{
    if(playTimer) togglePlay();
    applyFrame((currentFrameIdx+1)%DATA.frames.length);
  });
  $('#scenarioDots').querySelectorAll('.dot').forEach(d=>{
    d.addEventListener('click', ()=>{
      if(playTimer) togglePlay();
      applyFrame(parseInt(d.dataset.i,10));
    });
  });
  $('#scenarioPlay').addEventListener('click', togglePlay);
}

// -- взаимодействие с canvas ----------------------------------------------------------
function wireCanvas(){
  cv.addEventListener('mousedown', e=>{
    downPos = {x:e.offsetX, y:e.offsetY};
    const n = pick(e.offsetX, e.offsetY);
    if(n){ drag=n; n.vx=n.vy=0; reheatSim(0.28); }
    else pan={x:e.offsetX-view.x, y:e.offsetY-view.y};
    cv.style.cursor='grabbing';
  });
  cv.addEventListener('mousemove', e=>{
    if(drag){ const p=toWorld(e.offsetX,e.offsetY); drag.x=p.x; drag.y=p.y; drag.vx=drag.vy=0; needsRedraw=true; }
    else if(pan){ view.x=e.offsetX-pan.x; view.y=e.offsetY-pan.y; userAdjusted=true; needsRedraw=true; }
    else setHover(pick(e.offsetX,e.offsetY), e.offsetX, e.offsetY);
  });
  window.addEventListener('mouseup', e=>{
    if(downPos && (drag||pan)){
      const rect = cv.getBoundingClientRect();
      const ex = e.clientX - rect.left, ey = e.clientY - rect.top;
      if(Math.hypot(ex-downPos.x, ey-downPos.y) < 4){ select(pick(ex, ey)); }
    }
    drag=null; pan=null; downPos=null; cv.style.cursor='grab';
  });
  cv.addEventListener('mouseleave', ()=>{ setHover(null,0,0); });
  cv.addEventListener('wheel', e=>{
    e.preventDefault();
    userAdjusted = true;
    const s = e.deltaY<0 ? 1.1 : 0.9;
    const mx=e.offsetX, my=e.offsetY;
    view.x = mx-(mx-view.x)*s; view.y = my-(my-view.y)*s;
    view.z = Math.max(0.05, Math.min(view.z*s, 6));
    needsRedraw = true;
  }, {passive:false});
}
function wireUI(){
  $('#btnFit').addEventListener('click', fitView);
  $('#btnInfo').addEventListener('click', ()=>{ selected=null; showDetail(null); openDrawer(); computeActiveSet(); needsRedraw=true; });
  $('#drawerClose').addEventListener('click', ()=>select(null));
  document.querySelectorAll('.fbtn').forEach(b=>{
    b.addEventListener('click', ()=>{
      document.querySelectorAll('.fbtn').forEach(x=>x.classList.remove('active'));
      b.classList.add('active');
      filter.dec = b.dataset.dec;
      needsRedraw = true;
    });
  });
}

function boot(){
  cv = document.getElementById('c');
  ctx = cv.getContext('2d');
  tip = document.getElementById('tip');
  DPR = window.devicePixelRatio || 1;
  initGraph();
  resize();
  if(window.ResizeObserver) new ResizeObserver(resize).observe(document.getElementById('stage'));
  else window.addEventListener('resize', resize);
  scatterInitial();
  setupScenarioUI();
  applyFrame(0, {initial:true});
  wireCanvas();
  wireUI();
  if(REDUCE){ for(let i=0;i<MAX_FRAMES;i++) tick(); settled=true; }
  fitView();
  requestAnimationFrame(loop);
}
boot();
"""

_TEMPLATE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Iki — граф процесса · __TITLE_ID__</title>
<style>__STYLE__</style></head>
<body>
<p class="sr-only">__SR_SUMMARY__</p>
<div id="app">
  <div id="stage">
    <canvas id="c"></canvas>
    <div id="tip"></div>
  </div>
  <header id="topbar">
    <div class="mark">Iki <b>·</b> граф процесса</div>
    <div class="decision">__DECISION__</div>
    <div class="rid">__RID__</div>
  </header>
  <div id="ctrl">
    <details open>
      <summary><span class="tri"></span>Сценарии</summary>
      <div class="sec">
        <div id="scenarioRow">
          <button id="scenarioPrev" class="sbtn" aria-label="Предыдущий сценарий">◀</button>
          <button id="scenarioPlay" class="sbtn" aria-label="Автовоспроизведение">__ICON_PLAY__</button>
          <button id="scenarioNext" class="sbtn" aria-label="Следующий сценарий">▶</button>
        </div>
        <div id="scenarioLabel"></div>
        <div id="scenarioDots"></div>
        <div id="statsline"></div>
        <div id="scenarioUpsell" style="display:none">Смена условий и сценарии «а если» — на тарифах от Базового.</div>
      </div>
    </details>
    <details open>
      <summary><span class="tri"></span>Фильтры</summary>
      <div class="sec">
        <div class="filter-row" role="group" aria-label="Фильтр по решению">
          <button class="fbtn active" data-dec="">Все</button>
          <button class="fbtn" data-dec="1">Да</button>
          <button class="fbtn" data-dec="0">Нет</button>
        </div>
        <div id="legend"></div>
      </div>
    </details>
    <details>
      <summary><span class="tri"></span>Отображение</summary>
      <div class="sec">
        <div class="keyrow"><i style="background:#__YES_HEX__"></i>кремовая точка — ответ «да»</div>
        <div class="keyrow"><i style="background:#__NO_HEX__"></i>лососёвая точка — ответ «нет»</div>
        <div class="keyrow" style="margin-top:4px">размер точки — число связей</div>
        <div class="ctlrow">
          <button id="btnFit" class="cbtn">__ICON_FIT__ весь граф</button>
          <button id="btnInfo" class="cbtn">__ICON_INFO__ сводка</button>
        </div>
      </div>
    </details>
    <details>
      <summary><span class="tri"></span>Методика</summary>
      <div class="sec">
        <div class="method">Каждая точка — синтетический агент выборки; решение
        детерминировано, без LLM (ТЗ 1.1). Рёбра соединяют агентов с одинаковой
        причиной решения (ключевой фактор + да/нет) — движок считает каждого
        агента независимо, обмена сообщениями между агентами в модели нет
        (ТЗ 5.1). Смена сценария пересчитывает решения той же подвыборки на
        новых условиях. Отчёт и граф физически удаляются через 48 часов (ТЗ 8).</div>
      </div>
    </details>
  </div>
  <aside id="drawer" aria-label="Панель деталей">
    <div id="drawerHead"><span class="t">Детали</span>
      <button id="drawerClose" aria-label="Закрыть">✕</button></div>
    <div id="drawerBody"></div>
  </aside>
</div>
<script>__SCRIPT__</script>
</body></html>"""


def write_report_html(report: Report, path: str,
                      trace: Optional[List[Dict[str, Any]]] = None) -> str:
    """Сгенерировать самодостаточный .html-граф процесса (ТЗ 9)."""
    graph = build_graph(report, trace)
    graph["full_n"] = report.sample_size          # полное число агентов симуляции
    shown_n = graph.get("n", 0)
    if shown_n:
        shown_note = f"{shown_n:,}".replace(",", " ")
        if shown_n < report.sample_size:
            shown_note += " (случайная подвыборка)"
    else:
        shown_note = "агрегатная (без поагентных данных)"
    n_frames = len(graph.get("frames", []))
    params = [
        ("ID отчёта", report.id),
        ("География", report.geo),
        ("Тариф", report.tier),
        ("Продукт", report.product_ref),
        ("Полная выборка", f"{report.sample_size:,}".replace(",", " ")),
        ("Показано в графе", shown_note),
        ("Сценариев в графе", str(n_frames)),
        ("Итераций цикла", str(report.iterations)),
        ("Отклонение", f"{report.verdict.deviation:.0%} ({report.verdict.deviation_class})"),
        ("Вердикт КК", "пройден" if report.verdict.passed else "с замечаниями"),
    ]
    params_html = "".join(f"<tr><td>{_esc(k)}</td><td>{_esc(v)}</td></tr>" for k, v in params)
    sr_summary = (
        f"Граф процесса Iki. Решение: {report.decision_text}. {report.recommendation} "
        f"Показано {shown_n or 'агрегатно'} агентов из {report.sample_size}, сценариев: {n_frames}."
    )

    graph_json = json.dumps(graph, ensure_ascii=False).replace("</", "<\\/")
    script = (
        _SCRIPT
        .replace("__ICON_PLAY__", json.dumps(_ICON_PLAY))
        .replace("__ICON_PAUSE__", json.dumps(_ICON_PAUSE))
        .replace("__PARAMS_JS__", params_html.replace("`", "&#96;"))
        .replace("__GRAPH__", graph_json)
    )

    html = (
        _TEMPLATE
        .replace("__STYLE__", _STYLE)
        .replace("__SCRIPT__", script)
        .replace("__TITLE_ID__", _esc(report.id))
        .replace("__DECISION__", _esc(_trim(report.decision_text, 90)))
        .replace("__RID__", _esc(f"{report.geo} · {report.tier} · {report.id[:8]}"))
        .replace("__SR_SUMMARY__", _esc(sr_summary))
        .replace("__ICON_FIT__", _ICON_FIT)
        .replace("__ICON_INFO__", _ICON_INFO)
        .replace("__ICON_PLAY__", _ICON_PLAY)
        .replace("__YES_HEX__", _YES_HEX)
        .replace("__NO_HEX__", _NO_HEX)
    )
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(html, encoding="utf-8")
    return str(p)
