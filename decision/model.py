"""Модель данных слоя Decision Intelligence (Фаза 0).

Первичная сущность продукта — ``Decision``: не эфемерный отчёт, а долговечный
объект «решение с прогнозом, рекомендацией и планом мониторинга». ``Report``
становится одним из его представлений.

Плоские dataclasses с ``to_dict`` — по образцу :mod:`iki.models`, чтобы всё
сериализовалось в компактный детерминированный JSON и хранилось построчно
(NDJSON) в леджере. Все поля со значениями по умолчанию: объект собирается
инкрементально по мере готовности стадий пайплайна.

Записи леджера (``ForecastRecord`` / ``OutcomeRecord``) образуют пары
«прогноз↔факт» — топливо петли обратной связи, на которой калибровка со
временем повышает точность (Фаза 3). ``prediction_id`` детерминирован (md5 от
содержательных полей, БЕЗ времени) — одинаковый прогноз всегда даёт один и тот
же id, что обеспечивает идемпотентность записи и воспроизводимый джойн с фактом.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


def _stable_hash(payload: Dict[str, Any]) -> str:
    """Стабильный md5 от канонизированного JSON (детерминизм, без времени)."""
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
    return hashlib.md5(blob.encode("utf-8")).hexdigest()


def scenario_hash(geo: str, product_ref: str, decision_text: str,
                  scenario_params: Optional[Dict[str, Any]] = None) -> str:
    """Хэш сценарного среза прогноза — стабильный ключ «что именно спрошено».

    Одинаковые (гео, продукт, формулировка, параметры сценария) → один хэш;
    входит в ``prediction_id`` и служит ключом джойна прогноза с фактом.
    """
    return _stable_hash({
        "geo": geo, "product_ref": product_ref,
        "decision_text": (decision_text or "").strip().lower(),
        "scenario": scenario_params or {},
    })


# ==========================================================================
# Объект Decision и его части (первичная сущность продукта)
# ==========================================================================
@dataclass
class MonitoringTrigger:
    """Условие пересчёта решения: метрика, порог, направление срабатывания."""

    metric: str            # напр. "inflation", "competitor_price", "policy_rate"
    threshold: float
    direction: str = "above"  # "above" | "below" — сторона нарушения
    baseline: float = 0.0     # учтённое на момент решения значение (для зоны watch)
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MonitoringPlan:
    """План мониторинга последствий решения (детерминированно проверяется CLI)."""

    triggers: List[MonitoringTrigger] = field(default_factory=list)
    horizon_periods: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {"triggers": [t.to_dict() for t in self.triggers],
                "horizon_periods": self.horizon_periods}


@dataclass
class Option:
    """Один вариант действия в рамках решения (напр. «поднять цену на 5%»)."""

    key: str
    label: str
    scenario_ref: str = ""     # ссылка на сценарий/срез, по которому прогноз
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class OutcomeForecast:
    """Прогноз исхода одной опции: точечная доля «да» + интервал + разбор.

    ``interval_low``/``interval_high`` — калиброванный интервал (в Фазе 0 равны
    точечной оценке; честные границы даёт Фаза 2, conformal). ``static_yes_rate``
    и ``equilibrium_yes_rate`` считаются на ОДНОМ срезе выборки (``sample_scope``),
    чтобы их разность измеряла именно реактивность рынка (Фаза 1).
    """

    option_key: str
    yes_rate: float
    interval_low: float = 0.0
    interval_high: float = 1.0
    equilibrium_yes_rate: float = 0.0
    static_yes_rate: float = 0.0
    confidence: float = 0.0
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Recommendation:
    """Итоговая рекомендация: выбранная опция, уверенность, ранжирование."""

    chosen_option: str = ""
    confidence: float = 0.0
    ranking: List[str] = field(default_factory=list)
    separation: float = 0.0   # отрыв лидера от следующей опции (уверенность выбора)
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Decision:
    """Корневой объект принятия решения (долговечный, вне TTL отчётов)."""

    id: str
    created_at: float
    geo: str
    product_ref: str
    decision_text: str
    seed: int = 0
    population_version: str = ""
    prior_version: str = "neutral"
    options: List[Option] = field(default_factory=list)
    forecasts: List[OutcomeForecast] = field(default_factory=list)
    recommendation: Recommendation = field(default_factory=Recommendation)
    monitoring: MonitoringPlan = field(default_factory=MonitoringPlan)
    report_ref: str = ""       # id связанного Report-представления
    forecast_id: str = ""      # id записи прогноза в леджере
    #: "confirmed" (по умолчанию, как было ЕДИНСТВЕННОЕ поведение раньше) |
    #: "draft" -- предложено автономным демоном алертов (iki.alerts_daemon) из
    #: критичного сигнала скана, НЕ исполняется автоматически, ждёт просмотра
    #: человеком. Старые записи леджера без этого поля читаются как "confirmed"
    #: (см. потребителей — .get("status", "confirmed")).
    status: str = "confirmed"

    @staticmethod
    def new_id() -> str:
        import uuid
        return "d_" + uuid.uuid4().hex[:14]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "geo": self.geo,
            "product_ref": self.product_ref,
            "decision_text": self.decision_text,
            "seed": self.seed,
            "population_version": self.population_version,
            "prior_version": self.prior_version,
            "options": [o.to_dict() for o in self.options],
            "forecasts": [f.to_dict() for f in self.forecasts],
            "recommendation": self.recommendation.to_dict(),
            "monitoring": self.monitoring.to_dict(),
            "report_ref": self.report_ref,
            "forecast_id": self.forecast_id,
            "status": self.status,
        }


# ==========================================================================
# Записи леджера прогноз↔факт (топливо петли обучения точности)
# ==========================================================================
@dataclass
class ForecastRecord:
    """Снимок прогноза, записываемый в леджер (append-only, вне TTL).

    Часть полей (equilibrium/static, sigma2_*, regime_shifted, prices_star …)
    в Фазе 0 несут базовые значения и наполняются реактивной динамикой (Фаза 1)
    и методологией точности (Фаза 2); схема стабильна с самого начала, чтобы
    ранние прогнозы оставались сопоставимыми с фактами.
    """

    geo: str
    product_ref: str
    family: str
    scenario_hash: str
    decision_class: str            # "{family}:{deviation_class}:{regime_flag}"
    base_yes_rate: float
    equilibrium_yes_rate: float
    static_yes_rate: float
    # Границы калиброванного интервала вокруг equilibrium_yes_rate — тот же
    # half_width, что кладётся в OutcomeForecast.interval_low/high (build.py).
    # Дефолт (0.0, 0.0) — ВЫРОЖДЕННЫЙ интервал: означает «интервал не считался»
    # (Фаза 0/выключенная калибровка, или старая запись леджера без этих полей).
    # accuracy_summary() пропускает вырожденные пары при расчёте покрытия —
    # иначе coverage либо всегда 0% (старый баг), либо ложно ~100% при [0,1].
    interval_low: float = 0.0
    interval_high: float = 0.0
    sample_scope: str = "full"     # "full" | "subsample" — срез обеих величин
    peak_demand: float = 0.0
    avg_confidence: float = 0.0
    ensemble_spread: float = 0.0
    sigma2_scenario: float = 0.0
    sigma2_param: float = 0.0
    sigma2_pop: float = 0.0
    regime_shifted: bool = False
    top_sources: List[str] = field(default_factory=list)
    low_provenance: bool = False
    prices_star: List[float] = field(default_factory=list)
    sentiment_star: float = 0.0
    trust_star: float = 0.0
    converged_at: int = 0
    v_bar: float = 0.0
    calib_version: str = ""
    population_version: str = ""
    prior_version: str = "neutral"
    seed: int = 0
    sample_size: int = 0
    # -- причинный слой (Фаза 5, аддитивно) — топливо для атрибуции/discovery --
    # Заполняются только под флагом IKI_CAUSAL. compute_id их НЕ включает
    # (id прогноза стабилен), а to_dict скрывает их пустыми → при OFF выхлоп
    # байт-в-байт прежний (см. переопределённый to_dict ниже).
    root_vector: Dict[str, float] = field(default_factory=dict)
    model_channels: Dict[str, float] = field(default_factory=dict)
    scenario_levers: Dict[str, Any] = field(default_factory=dict)
    calibrated_coeffs: Dict[str, float] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    prediction_id: str = ""

    #: новые причинные ключи — удаляются из выхлопа, когда пусты (байт-совместимость)
    _CAUSAL_KEYS = ("root_vector", "model_channels", "scenario_levers",
                    "calibrated_coeffs")

    def __post_init__(self) -> None:
        if not self.prediction_id:
            self.prediction_id = self.compute_id()

    def compute_id(self) -> str:
        """Детерминированный id прогноза — от содержательных полей, БЕЗ времени.

        Одинаковый прогноз (тот же срез, версии моделей, seed, размер выборки)
        всегда даёт один id → идемпотентная запись и воспроизводимый джойн.
        """
        return "f_" + _stable_hash({
            "geo": self.geo, "product_ref": self.product_ref,
            "scenario_hash": self.scenario_hash,
            "decision_class": self.decision_class,
            "sample_scope": self.sample_scope,
            "calib_version": self.calib_version,
            "population_version": self.population_version,
            "prior_version": self.prior_version,
            "seed": self.seed, "sample_size": self.sample_size,
        })[:20]

    def to_dict(self) -> Dict[str, Any]:
        # ПЕРЕОПРЕДЕЛЁН (не голый asdict): пустые причинные ключи удаляются,
        # поэтому при выключенном IKI_CAUSAL строка леджера байт-в-байт прежняя.
        d = asdict(self)
        for k in self._CAUSAL_KEYS:
            if not d.get(k):
                d.pop(k, None)
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ForecastRecord":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class OutcomeRecord:
    """Фактический исход, сверяемый с прогнозом по ``prediction_id``."""

    prediction_id: str
    actual_yes_rate: float
    option_key: str = "base"
    sample_scope: str = "full"     # должен совпасть со scope прогноза
    actual_n: int = 0              # объём наблюдения → вес в калибровке
    in_interval: bool = False
    error: float = 0.0
    abs_pct_error: float = 0.0
    source: str = "manual"         # белый список интейка или "manual"
    observed_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "OutcomeRecord":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})
