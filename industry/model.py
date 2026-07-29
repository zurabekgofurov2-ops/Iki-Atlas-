"""Модель промышленности/логистики — активы (телеметрия) и поставщики (ряды).

Актив несёт признаки телеметрии (температура/вибрация/наработка/ошибки); часть может
ОТСУТСТВОВАТЬ (неполнота телеметрии — честно снижает уверенность). Поставщик несёт
ряды сроков и брака — для детекта дрейфа. Детерминированно.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class Asset:
    asset_id: str
    asset_type: str = "machine"
    # телеметрия (нормируется 0..1 порогами ниже); None = датчик недоступен
    temp: Optional[float] = None          # °C
    vibration: Optional[float] = None     # мм/с
    hours: Optional[float] = None         # наработка, ч
    error_rate: Optional[float] = None    # ошибок/час
    rated_hours: float = 40000.0          # ресурс до капремонта
    label: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Supplier:
    supplier_id: str
    lead_times: List[float] = field(default_factory=list)   # дни, по поставкам
    defect_rates: List[float] = field(default_factory=list)  # доля брака, по поставкам
    label: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


__all__ = ["Asset", "Supplier"]
