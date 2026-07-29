"""Прозрачность рассуждения — «стеклянный ящик»: лайндж МЫШЛЕНИЯ, а не только данных.

Собирает из отчёта «Мозга» полный, инспектируемый след рассуждения: какие механизмы
сработали (с провенансом — книга/страница/тир уверенности), через что прошёл эффект
(каскад), какие дисциплины тянули куда (линзы), где противоречия (мосты), и почему
(контрфактика). Не «что», а «ПОЧЕМУ, механизм за механизмом» — открыто к проверке.
Детерминированно.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


def _provenance_index(mechanisms) -> Dict[str, Dict[str, Any]]:
    """mechanism_id → провенанс (книга, извлекатель, тир уверенности, проверено)."""
    idx: Dict[str, Dict[str, Any]] = {}
    for m in mechanisms or []:
        prov = getattr(m, "provenance", None)
        idx[m.id] = {
            "cause": m.cause_key, "effect": m.effect_key,
            "discipline": m.discipline, "sign": m.sign, "form": m.form,
            "confidence_tier": m.confidence,
            "source": getattr(prov, "source_ref", "") if prov else "",
            "origin": getattr(prov, "origin", "") if prov else "",
            "verified_by": getattr(prov, "verified_by", "none") if prov else "none",
        }
    return idx


@dataclass
class ReasoningTrace:
    forecast_engine: Optional[float] = None
    forecast_integrated: Optional[float] = None
    confidence_shift: str = ""
    reasoning_chains: List[Dict[str, Any]] = field(default_factory=list)
    mechanisms_fired: List[Dict[str, Any]] = field(default_factory=list)
    perspectives: List[Dict[str, Any]] = field(default_factory=list)
    contradictions: List[Dict[str, Any]] = field(default_factory=list)
    counterfactual: Dict[str, Any] = field(default_factory=dict)
    graph_version: str = ""
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def build_trace(brain: Dict[str, Any], mechanisms=None,
                store_root: Optional[str] = None) -> ReasoningTrace:
    """Собрать полный след рассуждения из отчёта «Мозга» (+ провенанс механизмов)."""
    if not brain or not brain.get("enabled"):
        return ReasoningTrace(note="рассуждающий слой выключен")

    if mechanisms is None:
        try:
            from ..brain.stores import MechanismStore
            mechanisms = MechanismStore(store_root).load_active()
        except Exception:
            mechanisms = []
    prov = _provenance_index(mechanisms)

    unified = brain.get("unified", {})
    lenses = brain.get("lenses", {})
    cascade = brain.get("cascade", {})
    cf = brain.get("causal", {}).get("counterfactual", {})

    # цепочки рассуждения (через что прошёл эффект) с провенансом на каждом хопе
    chains = []
    fired_ids = set()
    for ch in cascade.get("chains", []):
        hops = []
        for h in ch.get("hops", []):
            mid = h.get("mechanism_id", "")
            fired_ids.add(mid)
            hops.append({"from": h.get("from"), "to": h.get("to"),
                         "direction": h.get("direction"), "form": h.get("form"),
                         "actor": h.get("actor"), "book": h.get("book"),
                         "mechanism_id": mid,
                         "confidence_tier": prov.get(mid, {}).get("confidence_tier")})
        chains.append({"target": ch.get("target"),
                       "final_direction": ch.get("final_direction"), "hops": hops})

    # какие механизмы сработали — с полным провенансом (тир/книга/проверено)
    for v in lenses.get("views", []):
        for mid in v.get("evidence", []):
            fired_ids.add(mid)
    mechanisms_fired = [{"mechanism_id": mid, **prov.get(mid, {})}
                        for mid in sorted(fired_ids) if mid]

    perspectives = [{"discipline": v.get("name"), "direction": v.get("direction"),
                     "reading": v.get("reading"),
                     "n_active": len(v.get("evidence", []))}
                    for v in lenses.get("views", []) if v.get("direction")]

    contradictions = [{"between": b.get("between"), "engine_says": b.get("engine_says"),
                       "brain_says": b.get("brain_says"),
                       "resolution": b.get("resolution")}
                      for b in unified.get("bridges", [])]

    return ReasoningTrace(
        forecast_engine=unified.get("forecast_engine"),
        forecast_integrated=unified.get("forecast_integrated"),
        confidence_shift=unified.get("confidence_shift", ""),
        reasoning_chains=chains, mechanisms_fired=mechanisms_fired,
        perspectives=perspectives, contradictions=contradictions,
        counterfactual={k: cf.get(k) for k in ("factual_yes", "counterfactual_yes",
                                               "delta") if k in cf},
        graph_version=brain.get("graph_version", ""),
        note=("полный лайндж рассуждения: механизмы с провенансом → каскад → "
              "перспективы → противоречия → контрфактика (открыто к проверке)"))


def render(trace: ReasoningTrace) -> str:
    """Человекочитаемый «стеклянный ящик» рассуждения."""
    L = []
    L.append(f"ПРОГНОЗ: движок {trace.forecast_engine} → интеграл "
             f"{trace.forecast_integrated} (доверие: {trace.confidence_shift})")
    if trace.counterfactual.get("delta") is not None:
        L.append(f"КОНТРФАКТИКА (почему): без рычага было бы "
                 f"{trace.counterfactual.get('counterfactual_yes')}, "
                 f"эффект рычага {trace.counterfactual.get('delta')}")
    if trace.reasoning_chains:
        L.append("ЦЕПОЧКИ (через что):")
        for ch in trace.reasoning_chains[:4]:
            path = " → ".join([ch["hops"][0]["from"]] + [h["to"] for h in ch["hops"]]) \
                if ch["hops"] else ch["target"]
            books = "; ".join(sorted({h["book"] for h in ch["hops"] if h.get("book")}))
            L.append(f"  {path}  [{ch['final_direction']}]  ← {books}")
    if trace.perspectives:
        L.append("ПЕРСПЕКТИВЫ:")
        for p in trace.perspectives:
            L.append(f"  {p['discipline']}: dir {p['direction']:+d} ({p['n_active']} мех.)")
    if trace.contradictions:
        L.append("ПРОТИВОРЕЧИЯ (мосты):")
        for c in trace.contradictions[:4]:
            L.append(f"  {c['between'][0]}={c['engine_says']:+d} vs "
                     f"{c['between'][1]}={c['brain_says']:+d}")
    L.append(f"МЕХАНИЗМОВ СРАБОТАЛО: {len(trace.mechanisms_fired)} "
             f"(каждый с книгой/тиром/проверено) · граф {trace.graph_version}")
    return "\n".join(L)


__all__ = ["ReasoningTrace", "build_trace", "render"]
