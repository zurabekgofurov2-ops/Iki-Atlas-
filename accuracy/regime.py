"""Детектор смены макрорежима (Слой A, механизм 5).

Когда текущая макросреда далеко отходит от «нормального» якоря калибровки
(инфляция ``_INFLATION_ANCHOR``, ставка ``_RATE_ANCHOR``), модель, настроенная
на нормальный режим, менее надёжна — интервал честно расширяется, а класс
отклонения в контроле качества понижается.

Чистая детерминированная арифметика по числам интейка.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict

from ..engine.calibration import _INFLATION_ANCHOR, _RATE_ANCHOR

_INFLATION_SPREAD = 0.04     # «нормальный» разброс инфляции
_RATE_SPREAD = 0.05          # «нормальный» разброс ставки
_Z_THRESHOLD = 1.5           # порог отклонения (в СКО якоря)
_WIDEN_K = 0.35              # сила расширения интервала за порогом
_WIDEN_CAP = 1.9


@dataclass
class RegimeResult:
    shifted: bool
    z_inflation: float
    z_rate: float
    z_max: float
    widen_factor: float
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "shifted": self.shifted,
            "z_inflation": round(self.z_inflation, 3),
            "z_rate": round(self.z_rate, 3),
            "z_max": round(self.z_max, 3),
            "widen_factor": round(self.widen_factor, 3),
            "note": self.note,
        }


def detect_regime(machine_numeric: Dict[str, float]) -> RegimeResult:
    """Оценить, сместился ли макрорежим относительно якорей калибровки."""
    numeric = machine_numeric or {}
    inflation = float(numeric.get("central_bank.inflation_rate", _INFLATION_ANCHOR))
    rate = float(numeric.get("central_bank.policy_rate", _RATE_ANCHOR))
    z_inf = abs(inflation - _INFLATION_ANCHOR) / _INFLATION_SPREAD
    z_rate = abs(rate - _RATE_ANCHOR) / _RATE_SPREAD
    z_max = max(z_inf, z_rate)
    shifted = z_max > _Z_THRESHOLD
    widen = 1.0 + _WIDEN_K * max(0.0, z_max - _Z_THRESHOLD)
    widen = min(widen, _WIDEN_CAP)
    note = ("макрорежим смещён относительно нормы — интервал расширен"
            if shifted else "макрорежим в норме")
    return RegimeResult(shifted=shifted, z_inflation=z_inf, z_rate=z_rate,
                        z_max=z_max, widen_factor=widen, note=note)
