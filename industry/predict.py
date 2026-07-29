"""Предиктивное обслуживание и устойчивость цепочек — с честной деградацией.

Риск отказа актива из доступных признаков телеметрии; ПРИ ОТСУТСТВИИ датчиков
уверенность честно снижается (не выдаём точность, которой нет). Дрейф поставщика —
сдвиг сроков/брака относительно базлайна (риск «дрейфа», названный владельцем).
Детерминированно.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .model import Asset, Supplier

#: пороги нормировки признака в риск [0..1] ПО ТИПУ АКТИВА: (норма, критично, вес).
#: Раньше был один жёстко зашитый профиль на ЛЮБОЙ asset_type -- честно неверно:
#: у котла рабочая температура 150-250°C, у чиллера -- 5-25°C, у обычной машины/
#: двигателя -- совсем другой диапазон; общий порог "60/95°C" для всех подряд либо
#: постоянно паникует на котле, либо никогда не сработает на чиллере. Значения ниже --
#: разумные, широко распространённые инженерные ориентиры (не сертифицированный
#: отраслевой стандарт под каждого производителя) -- честная граница, как и у
#: остальной платформы. "machine" -- обобщённый профиль-фолбэк для неизвестного/
#: непрофильного asset_type (см. failure_risk: тогда честно помечаем это в note,
#: а не молча делаем вид, что порог откалиброван под конкретный тип).
_ASSET_TYPE_PROFILES: Dict[str, Dict[str, Tuple[float, float, float]]] = {
    "machine":     {"temp": (60.0, 95.0, 0.3), "vibration": (2.0, 8.0, 0.3),
                    "error_rate": (0.1, 2.0, 0.2)},
    "motor":       {"temp": (70.0, 110.0, 0.3), "vibration": (2.0, 7.0, 0.3),
                    "error_rate": (0.1, 2.0, 0.2)},
    "pump":        {"temp": (60.0, 100.0, 0.25), "vibration": (1.5, 6.0, 0.35),
                    "error_rate": (0.1, 2.0, 0.2)},
    "compressor":  {"temp": (60.0, 120.0, 0.3), "vibration": (2.0, 9.0, 0.3),
                    "error_rate": (0.1, 2.0, 0.2)},
    "boiler":      {"temp": (150.0, 250.0, 0.4), "vibration": (1.0, 4.0, 0.2),
                    "error_rate": (0.1, 2.0, 0.2)},
    "chiller":     {"temp": (5.0, 25.0, 0.3), "vibration": (1.0, 5.0, 0.3),
                    "error_rate": (0.1, 2.0, 0.2)},
}

#: физически правдоподобный диапазон значения датчика -- ВНЕ его показание не
#: становится "критическим отказом", а честно исключается как похожее на брак
#: данных (неверный маппинг поля источника, битый датчик, единицы измерения
#: перепутаны). Пойман вживую: CSV с выручкой по региону по ошибке смаплен в
#: поле "temp" -- без этой проверки платформа молча выдавала failure_risk=1.0
#: (актив "горит") по значению 800000, хотя это вообще не температура.
_PLAUSIBLE_RANGE: Dict[str, Tuple[float, float]] = {
    "temp": (-50.0, 400.0), "vibration": (0.0, 50.0), "error_rate": (0.0, 100.0),
}


def _norm(v: float, ok: float, crit: float) -> float:
    if v <= ok:
        return 0.0
    if v >= crit:
        return 1.0
    return (v - ok) / (crit - ok)


def failure_risk(a: Asset) -> Dict[str, Any]:
    """Риск отказа [0..1] + оценка остаточного ресурса; уверенность по полноте данных.

    Пороги калибруются по ``a.asset_type`` (см. ``_ASSET_TYPE_PROFILES``); значения
    вне физически правдоподобного диапазона исключаются из расчёта и попадают в
    ``warnings``, а не превращаются в фиктивный максимальный риск."""
    profile = _ASSET_TYPE_PROFILES.get(a.asset_type, _ASSET_TYPE_PROFILES["machine"])
    generic_fallback = a.asset_type not in _ASSET_TYPE_PROFILES
    contribs: Dict[str, float] = {}
    warnings: List[str] = []
    weight_present = 0.0
    risk_acc = 0.0
    for key, (ok, crit, w) in profile.items():
        val = getattr(a, key)
        if val is None:
            continue
        val = float(val)
        lo, hi = _PLAUSIBLE_RANGE[key]
        if val < lo or val > hi:
            warnings.append(
                f"{key}={val:g} вне правдоподобного диапазона [{lo:g}, {hi:g}] -- "
                "похоже на ошибку датчика/маппинга поля источника, исключено из расчёта риска")
            continue
        r = _norm(val, ok, crit)
        contribs[key] = round(r, 3)
        risk_acc += w * r
        weight_present += w
    # износ по наработке (если есть)
    wear = None
    if a.hours is not None and a.rated_hours > 0:
        wear = min(1.0, a.hours / a.rated_hours)
        contribs["wear"] = round(wear, 3)
        risk_acc += 0.2 * wear
        weight_present += 0.2

    total_weight = sum(w for _o, _c, w in profile.values()) + 0.2
    coverage = weight_present / total_weight
    # риск считаем по ДОСТУПНЫМ признакам (нормируем на присутствующий вес)
    risk = (risk_acc / weight_present) if weight_present > 0 else 0.0
    confidence = "low" if coverage < 0.4 else ("medium" if coverage < 0.8 else "high")
    rul_frac = max(0.0, 1.0 - risk) * (1.0 - (wear or 0.0))
    if generic_fallback:
        warnings.append(
            f"тип актива «{a.asset_type}» не в профиле калибровки — применены "
            "обобщённые пороги («machine»), могут не подходить для этого оборудования")
    return {"asset_id": a.asset_id, "failure_risk": round(risk, 4),
            "data_coverage": round(coverage, 3), "confidence": confidence,
            "remaining_life_frac": round(rul_frac, 3), "factors": contribs,
            "warnings": warnings,
            "note": ("НЕПОЛНАЯ телеметрия — риск ориентировочный, дозаведите датчики"
                     if confidence == "low" else "риск по доступной телеметрии")}


def _mean(xs: List[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def supplier_drift(s: Supplier, baseline_frac: float = 0.5,
                   drift_tol: float = 0.2) -> Dict[str, Any]:
    """Дрейф поставщика: сроки/брак недавних поставок vs собственный базлайн."""
    def split(series):
        if len(series) < 4:
            return None, None
        k = max(1, int(len(series) * baseline_frac))
        return series[:k], series[k:]

    lt_base, lt_cur = split(s.lead_times)
    df_base, df_cur = split(s.defect_rates)
    if lt_base is None and df_base is None:
        return {"supplier_id": s.supplier_id, "drift": None,
                "note": "мало истории — дрейф неопределим"}
    signals = {}
    drift = 0.0
    if lt_base:
        lt_change = (_mean(lt_cur) - _mean(lt_base)) / (_mean(lt_base) + 1e-9)
        signals["lead_time_change"] = round(lt_change, 3)
        if lt_change >= drift_tol:
            drift = max(drift, min(1.0, lt_change))
    if df_base:
        df_change = _mean(df_cur) - _mean(df_base)
        signals["defect_rate_change"] = round(df_change, 4)
        if df_change >= drift_tol * 0.1:
            drift = max(drift, min(1.0, df_change * 5))
    return {"supplier_id": s.supplier_id, "drift": round(drift, 4),
            "drifting": drift >= 0.2, "signals": signals,
            "note": ("поставщик ДРЕЙФУЕТ (сроки/брак ухудшаются) — риск для цепочки"
                     if drift >= 0.2 else "в пределах базлайна")}


#: минимум снимков телеметрии, чтобы честно судить о ТРЕНДЕ (не путать с
#: разовым порогом отказа) -- та же граница, что у supplier_drift.split()
_MIN_HISTORY_FOR_ASSET_DRIFT = 4

#: тот же порог, что у supplier_drift -- доля "расстояния от нормы до
#: критического" (см. _ASSET_TYPE_PROFILES), на которую сдвинулось среднее
#: показание между базлайном и текущим отрезком истории, чтобы честно
#: называться "ухудшением", а не шумом одного снимка
_ASSET_DRIFT_TOL = 0.2


def asset_drift(history: List[Asset], baseline_frac: float = 0.5,
                drift_tol: float = _ASSET_DRIFT_TOL) -> Dict[str, Any]:
    """Дрейф ПОКАЗАНИЙ одного актива во времени — та же дисциплина, что
    ``supplier_drift`` (база vs текущий отрезок истории), но для истории
    телеметрии актива, а не рядов поставщика. Ловит УХУДШЕНИЕ тренда
    (температура/вибрация/ошибки ползут к критическому порогу) РАНЬШЕ, чем
    ``failure_risk`` среагирует на последний снимок — последний снимок сам по
    себе может быть ещё "в норме", пока тренд уже виден на горизонте истории.

    ``history`` — снимки ОДНОГО актива в ХРОНОЛОГИЧЕСКОМ порядке (см.
    ``IndustryStore.asset_history`` — порядок строк append-only журнала УЖЕ
    хронологический, отдельная метка времени не нужна). Честная деградация:
    < ``_MIN_HISTORY_FOR_ASSET_DRIFT`` снимков — дрейф не определяется, не
    выдумываем тренд по одному-двум наблюдениям."""
    if len(history) < _MIN_HISTORY_FOR_ASSET_DRIFT:
        return {"asset_id": history[-1].asset_id if history else None, "drift": None,
                "drifting": False, "signals": {},
                "note": "мало истории — тренд неопределим"}

    asset_id = history[-1].asset_id
    asset_type = history[-1].asset_type
    profile = _ASSET_TYPE_PROFILES.get(asset_type, _ASSET_TYPE_PROFILES["machine"])

    k = max(1, int(len(history) * baseline_frac))
    base, cur = history[:k], history[k:]
    if not cur:
        return {"asset_id": asset_id, "drift": None, "drifting": False, "signals": {},
                "note": "мало истории — тренд неопределим"}

    signals: Dict[str, float] = {}
    drift = 0.0
    for key, (ok, crit, _w) in profile.items():
        lo, hi = _PLAUSIBLE_RANGE[key]
        base_vals = [v for v in (getattr(a, key) for a in base)
                    if isinstance(v, (int, float)) and lo <= v <= hi]
        cur_vals = [v for v in (getattr(a, key) for a in cur)
                   if isinstance(v, (int, float)) and lo <= v <= hi]
        span = crit - ok
        if not base_vals or not cur_vals or span <= 0:
            continue   # нет данных на один из отрезков -- честно пропускаем признак
        change = (_mean(cur_vals) - _mean(base_vals)) / span
        signals[f"{key}_change"] = round(change, 4)
        if change >= drift_tol:
            drift = max(drift, min(1.0, change))

    drifting = drift >= drift_tol
    return {"asset_id": asset_id, "drift": round(drift, 4), "drifting": drifting,
            "signals": signals,
            "note": ("показания УХУДШАЮТСЯ (тренд к критическому порогу) — стоит "
                     "проверить актив ДО фактического отказа"
                     if drifting else "тренд в пределах базлайна")}


def resilience(assets: List[Asset], suppliers: List[Supplier],
               asset_histories: Optional[Dict[str, List[Asset]]] = None) -> Dict[str, Any]:
    """Сводная устойчивость: доля активов высокого риска + дрейфующих
    поставщиков + (при наличии истории) активов с УХУДШАЮЩИМСЯ трендом,
    который ``failure_risk`` по последнему снимку ещё не поймал.

    ``asset_histories`` — необязательный ``{asset_id: [снимки...]}`` (см.
    ``IndustryStore.all_asset_history``); не передан — поведение БАЙТ-В-БАЙТ
    как раньше (обратная совместимость)."""
    ar = [failure_risk(a) for a in assets]
    sr = [supplier_drift(s) for s in suppliers]
    high_assets = [r["asset_id"] for r in ar if r["failure_risk"] >= 0.6]
    drifting = [r["supplier_id"] for r in sr if r.get("drifting")]

    worsening: List[str] = []
    if asset_histories:
        for aid, hist in asset_histories.items():
            if aid in high_assets:
                continue   # уже в списке высокого риска -- не дублируем сигнал
            if asset_drift(hist).get("drifting"):
                worsening.append(aid)

    n = max(1, len(assets))
    score = round(1.0 - (len(high_assets) / n) * 0.6
                 - (len(drifting) / max(1, len(suppliers))) * 0.4
                 - (len(worsening) / n) * 0.2, 3)
    return {"resilience_score": max(0.0, score),
            "assets_high_risk": high_assets, "suppliers_drifting": drifting,
            "assets_worsening": worsening,
            "note": "предиктивное обслуживание + устойчивость цепочки (лиды к действию)"}


__all__ = ["failure_risk", "supplier_drift", "asset_drift", "resilience"]
