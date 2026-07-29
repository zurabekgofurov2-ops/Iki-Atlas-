"""Проверка мониторинга последствий решения (Фаза 4) — офлайн, детерминирована.

Рабочий контур срабатывания: свежий снимок макро/рынка сравнивается с
зафиксированными в ``Decision.monitoring.triggers`` порогами. Возвращает
статус ``ok`` / ``watch`` / ``breach`` по каждому триггеру и общий вердикт.
НЕ вебхук в ядро — дёргается офлайн-командой ``iki monitor`` или внешним
планировщиком, поэтому офлайн-инвариант цел.
"""

from __future__ import annotations

from typing import Any, Dict, List

_WATCH_FRACTION = 0.8    # приблизился к порогу на 80% пути от текущего → watch


def _trigger_status(threshold: float, direction: str, current: float,
                    baseline: float) -> str:
    """Статус одного триггера с зоной внимания перед нарушением."""
    if direction == "above":
        if current >= threshold:
            return "breach"
        span = threshold - baseline
        if span > 0 and (current - baseline) >= _WATCH_FRACTION * span:
            return "watch"
        return "ok"
    # direction == "below"
    if current <= threshold:
        return "breach"
    span = baseline - threshold
    if span > 0 and (baseline - current) >= _WATCH_FRACTION * span:
        return "watch"
    return "ok"


def check_monitoring(decision: Dict[str, Any],
                     current_numeric: Dict[str, float]) -> Dict[str, Any]:
    """Сверить свежий снимок с порогами решения. Общий статус — худший из триггеров."""
    plan = (decision or {}).get("monitoring", {}) or {}
    triggers = plan.get("triggers", []) or []
    numeric = current_numeric or {}
    results: List[Dict[str, Any]] = []
    order = {"ok": 0, "watch": 1, "unknown": 1, "breach": 2}
    worst = "ok"
    for t in triggers:
        metric = t.get("metric")
        threshold = float(t.get("threshold", 0.0))
        direction = t.get("direction", "above")
        cur = numeric.get(metric)
        if cur is None:
            status = "unknown"
            row = {"metric": metric, "threshold": threshold,
                   "direction": direction, "current": None, "status": status}
        else:
            # учтённое значение хранится в самом триггере (build_monitoring);
            # для старых триггеров без baseline — консервативная реконструкция.
            if "baseline" in t:
                baseline = float(t["baseline"])
            else:
                baseline = (threshold - 0.03 if direction == "above"
                            else threshold + 0.05)
            status = _trigger_status(threshold, direction, float(cur), baseline)
            row = {"metric": metric, "threshold": threshold,
                   "direction": direction, "current": float(cur), "status": status}
        results.append(row)
        # unknown раньше явно НЕ мог стать итоговым статусом (подавлялся до
        # «ok»): полностью отсутствующий снимок метрик выглядел как «всё
        # спокойно», хотя ничего не проверено. Теперь unknown реально
        # поднимает вердикт выше ok (наравне с watch), а breach — всё ещё
        # решающий приоритет.
        if order.get(status, 1) > order.get(worst, 0):
            worst = status
    return {"status": worst, "triggers": results,
            "horizon_periods": plan.get("horizon_periods", 0)}
