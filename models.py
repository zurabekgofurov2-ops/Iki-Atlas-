"""Модели данных платформы Iki.

Все структуры — обычные dataclasses с сериализацией в/из JSON, чтобы популяция
хранилась как компактные детерминированные JSON-профили (ТЗ, раздел 4.2), а
отчёты и агрегаты легко проходили через API.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


# ==========================================================================
# Агент популяции (ТЗ, раздел 4.2)
# ==========================================================================
@dataclass(slots=True)
class AgentProfile:
    """Детерминированный профиль одного микроагента.

    Базовые поля — ровно из схемы ТЗ 4.2. Дополнительно несём ``observance``
    (религиозность ∈ [0,1]) — этого требует слагаемое Comply движка
    (engine-spec 3.2): штраф за рибу пропорционален религиозности.
    """

    age: int
    income: int  # располагаемый доход в месяц, в сумах
    region: str
    married: bool
    children: int
    religion: str
    profession: str
    business_owner: bool
    risk_aversion: float
    observance: float = 0.0

    @property
    def adults(self) -> int:
        """Число взрослых в домохозяйстве (для шкалы эквивалентности ОЭСР)."""
        return 2 if self.married else 1

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "AgentProfile":
        return cls(
            age=int(d["age"]),
            income=int(d["income"]),
            region=str(d["region"]),
            married=bool(d["married"]),
            children=int(d["children"]),
            religion=str(d["religion"]),
            profession=str(d["profession"]),
            business_owner=bool(d["business_owner"]),
            risk_aversion=float(d["risk_aversion"]),
            observance=float(d.get("observance", 0.0)),
        )


# ==========================================================================
# Сценарий — распределяемое условие для чёрных ящиков
# ==========================================================================
@dataclass
class Scenario:
    """Одно тестируемое условие, распределяемое среди всех агентов (ТЗ 5.1).

    Формулируется Функциями Claude 3/4/5. Каждый агент отвечает да/нет через
    движок; сам сценарий одинаков для всей выборки.
    """

    product: str  # семейство продукта: credit | insurance | deposit | general
    product_ref: str  # конкретный продукт (ключ в products.py)
    description: str = ""
    price_change: float = 0.0  # dp — относительное изменение цены/ставки
    price: float = 0.0  # опорная цена товара/покупки (для m_share)
    payment: float = 0.0  # периодический платёж (для барьера доступности)
    substitutes: float = 1.0  # доступность заменителей (m_sub), вход сценария
    riba: bool = False  # продукт процентный (потенциальная риба)
    sharia_alt: bool = False  # предложена шариатская структура
    haram: bool = False  # харам-товар (алкоголь и т.п.) — религиозный штраф
    features: Dict[str, float] = field(default_factory=dict)  # неценовые условия
    # -- каналы реактивной динамики рынка (Фаза 1) -----------------------
    # Экзогенный аддитивный сдвиг базовой склонности от состояния рынка
    # (тон СМИ, доверие к категории). Прибавляется к a0 в движке. По умолчанию
    # 0.0 → сценарии без реактивности считаются побитово как раньше.
    a0_shift: float = 0.0
    # Переопределение порога доступности (DTI) регулятором на период
    # (ужесточение/субсидия). None → используется базовый product.theta_afford.
    theta_afford_override: "Optional[float]" = None

    def to_engine_dict(self) -> Dict[str, Any]:
        return {
            "price_change": self.price_change,
            "price": self.price,
            "payment": self.payment,
            "substitutes": self.substitutes,
            "riba": self.riba,
            "sharia_alt": self.sharia_alt,
            "haram": self.haram,
            "features": dict(self.features),
            "a0_shift": self.a0_shift,
            "theta_afford_override": self.theta_afford_override,
        }

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ==========================================================================
# Спецификация продукта — коэффициенты Stage 0 движка (engine-spec, раздел 4)
# ==========================================================================
@dataclass
class ProductSpec:
    """Стартовые (Stage 0) коэффициенты движка для конкретного продукта."""

    key: str
    family: str  # credit | insurance | deposit | general
    label: str
    a0: float  # базовая склонность
    kappa_p: float  # масштаб ценового слагаемого
    kappa_y: float  # масштаб доходного слагаемого
    kappa_r: float  # масштаб слагаемого риска
    kappa_c: float  # масштаб штрафа соответствия шариату
    eps_base: float  # базовая ценовая эластичность продукта
    b_inc: float  # показатель доходного модификатора эластичности
    eta: float  # эластичность спроса по доходу
    theta_afford: float  # порог долговой нагрузки (DTI)
    income_ref: float  # опорный (медианный) доход; переопределяется по региону
    beta: Dict[str, float] = field(default_factory=dict)  # веса неценовых features

    def with_income_ref(self, income_ref: float) -> "ProductSpec":
        """Копия с региональным медианным доходом (income_ref из geo)."""
        d = asdict(self)
        d["income_ref"] = float(income_ref)
        return ProductSpec(**d)

    def to_engine_dict(self) -> Dict[str, Any]:
        return {
            "family": self.family,
            "a0": self.a0,
            "kappa_p": self.kappa_p,
            "kappa_y": self.kappa_y,
            "kappa_r": self.kappa_r,
            "kappa_c": self.kappa_c,
            "eps_base": self.eps_base,
            "b_inc": self.b_inc,
            "eta": self.eta,
            "theta_afford": self.theta_afford,
            "income_ref": self.income_ref,
            "beta": dict(self.beta),
        }


# ==========================================================================
# Решение движка по одному агенту (ТЗ раздел 9, engine-spec 3.4)
# ==========================================================================
@dataclass(slots=True)
class Decision:
    decision: int  # 1 = да, 0 = нет
    confidence: float  # 0.5..1.0
    key_factor: str  # человекочитаемая метка ключевого фактора
    V: float  # индекс полезности
    contrib: Dict[str, float]  # знаковые вклады слагаемых
    # стабильный код слагаемого (base/price/income/risk/afford/demo/comply/feat),
    # в отличие от key_factor не зависит от формулировки сценария — используется
    # графом процесса (reports/html_viz.py) для группировки/раскраски узлов-агентов.
    key_term: str = ""


# ==========================================================================
# Агрегат поведения групп (ТЗ, Алгоритм 2)
# ==========================================================================
@dataclass
class SegmentStat:
    name: str
    n: int
    yes_rate: float
    avg_confidence: float
    dominant_factor: str


@dataclass
class Aggregate:
    n: int
    yes_rate: float
    avg_confidence: float
    dominant_factors: Dict[str, int]  # key_factor -> count
    segments: Dict[str, List[SegmentStat]]  # измерение -> список сегментов
    label: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "n": self.n,
            "yes_rate": self.yes_rate,
            "avg_confidence": self.avg_confidence,
            "dominant_factors": self.dominant_factors,
            "segments": {
                dim: [asdict(s) for s in stats]
                for dim, stats in self.segments.items()
            },
        }


# ==========================================================================
# Гипотеза (ТЗ, Функция 5 / Алгоритмы 3–4)
# ==========================================================================
@dataclass
class Hypothesis:
    statement: str
    scenario: Scenario
    rationale: str = ""
    # заполняется после проверки (Чёрный ящик №3 / Алгоритм 4)
    supported: Optional[bool] = None
    yes_rate: Optional[float] = None
    effect: Optional[float] = None  # изменение yes_rate против базового
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "statement": self.statement,
            "rationale": self.rationale,
            "supported": self.supported,
            "yes_rate": self.yes_rate,
            "effect": self.effect,
            "note": self.note,
            "scenario": self.scenario.to_dict(),
        }
        return d


# ==========================================================================
# Вердикт контроля качества (ТЗ, Алгоритм 5)
# ==========================================================================
@dataclass
class QCVerdict:
    passed: bool
    completeness_ok: bool
    force_majeure_ok: bool
    deviation_class: str  # probable | unlikely | black_swan
    deviation: float
    notes: List[str] = field(default_factory=list)


# ==========================================================================
# Итоговый отчёт (ТЗ, разделы 8, 10, 13-модуль выдачи)
# ==========================================================================
@dataclass
class Report:
    id: str
    created_at: float
    expires_at: float
    geo: str
    tier: str
    decision_text: str
    product_ref: str
    recommendation: str
    summary: str
    verdict: QCVerdict
    iterations: int
    sample_size: int
    aggregates: List[Aggregate]
    hypotheses: List[Hypothesis]
    external_contour: Dict[str, Any]
    docx_path: Optional[str] = None
    html_path: Optional[str] = None
    # Книга .xlsx с теми же цифрами: Word отвечает «что решать», Excel — «покажи
    # цифры, я пересчитаю сам». Excel стоит отдельным требованием во всех
    # разобранных вакансиях аналитика; без выгрузки отчёт переписывают руками.
    xlsx_path: Optional[str] = None
    # Последовательность кадров (профиль+решение по одной и той же подвыборке
    # агентов) для графа процесса, ТЗ 9 — видимость логики на уровне
    # атомарного вывода, показанная по каждому проверенному сценарию отдельно
    # (базовый / «а если» / гипотезы), чтобы граф мог анимированно показать,
    # как смена условий меняет поведение популяции. См.
    # config.GRAPH_SAMPLE_MIN/MAX/SCALE. Пусто для отчётов, собранных не через
    # Pipeline (например, в тестах) — html_viz тогда рисует агрегатный граф
    # без агентов.
    agent_frames: List[Dict[str, Any]] = field(default_factory=list)
    # Протокол опроса ЧЯ№1 (видимый процесс): вопрос, сеть связей, волны
    # влияния, распределение причин, поимённая выборка ответов.
    survey_protocol: Dict[str, Any] = field(default_factory=dict)
    # Отчёт калибровки движка (Stage 1–2, engine-spec 7): коэффициенты
    # подстроены под макрорежим из данных сети; для всех тарифов.
    calibration: Dict[str, Any] = field(default_factory=dict)
    # Динамика во времени (engine-spec 8): кривая принятия по периодам с
    # учётом сетевых эффектов (сарафанное радио по социальному графу).
    dynamics: Dict[str, Any] = field(default_factory=dict)
    # Компактные строки для живой карты браузера (каждый агент выборки до
    # MAP_AGENTS_CAP): [age, income, region, married, children, religion,
    # profession, observance, dec, conf, term, factor]. В report.json НЕ
    # попадают — lifecycle пишет их отдельным agents.json и очищает поле.
    map_agents: List[List[Any]] = field(default_factory=list)

    # -- слой Decision Intelligence (аддитивно, за флагом decision_mode) --
    # Report становится ОДНИМ из представлений долговечного объекта Decision:
    # decision_id/forecast_id ссылаются на него и на запись прогноза в леджере
    # (iki.decision). Эти поля surface-ятся в JSON ТОЛЬКО когда decision_mode
    # их заполнил (decision_id задан) — при выключенном флаге to_dict побитово
    # совпадает со старым выводом (обратная совместимость, ТЗ-инвариант 4).
    decision_id: Optional[str] = None
    forecast_id: Optional[str] = None
    calibrated_confidence: Dict[str, Any] = field(default_factory=dict)
    monitoring: Dict[str, Any] = field(default_factory=dict)
    options_forecast: List[Dict[str, Any]] = field(default_factory=list)
    accuracy: Dict[str, Any] = field(default_factory=dict)

    # -- рассуждающий слой «Мозг» (аддитивно, за флагом IKI_BRAIN) --
    # Заполняется только когда флаг включён и слой отработал; при выключенном
    # флаге поле пусто и в to_dict НЕ surface-ится → JSON байт-в-байт прежний.
    brain: Dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:16]

    def to_dict(self) -> Dict[str, Any]:
        out = {
            "id": self.id,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "geo": self.geo,
            "tier": self.tier,
            "decision_text": self.decision_text,
            "product_ref": self.product_ref,
            "recommendation": self.recommendation,
            "summary": self.summary,
            "verdict": asdict(self.verdict),
            "iterations": self.iterations,
            "sample_size": self.sample_size,
            "aggregates": [a.to_dict() for a in self.aggregates],
            "hypotheses": [h.to_dict() for h in self.hypotheses],
            "external_contour": self.external_contour,
            "docx_path": self.docx_path,
            "html_path": self.html_path,
            "agent_frames": self.agent_frames,
            "survey_protocol": self.survey_protocol,
            "calibration": self.calibration,
            "dynamics": self.dynamics,
        }
        # Ключи Decision Intelligence добавляются ТОЛЬКО когда режим решений или
        # методология точности их заполнили — иначе консюмеры report.json видят
        # ровно прежний набор ключей (обратная совместимость, ТЗ-инвариант 4).
        if self.decision_id or self.accuracy or self.calibrated_confidence:
            out["decision_id"] = self.decision_id
            out["forecast_id"] = self.forecast_id
            out["calibrated_confidence"] = self.calibrated_confidence
            out["monitoring"] = self.monitoring
            out["options_forecast"] = self.options_forecast
            out["accuracy"] = self.accuracy
        # Слой «Мозг» surface-ится ОТДЕЛЬНО и только когда заполнен — при
        # выключенном IKI_BRAIN набор ключей ровно прежний (ТЗ-инвариант 4).
        if self.brain:
            out["brain"] = self.brain
        return out


# ==========================================================================
# Контекст прогона одного цикла
# ==========================================================================
@dataclass
class RunContext:
    geo: str
    tier: str
    product_ref: str
    decision_text: str
    user_inputs: Dict[str, Any] = field(default_factory=dict)
    sample_size: int = 0
    seed: int = 0
    started_at: float = field(default_factory=time.time)
