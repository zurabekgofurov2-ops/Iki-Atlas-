"""Модель реагирования — регионы, ресурсы, узлы снабжения (АГРЕГАТЫ, без лиц).

Работает на региональных счётчиках (случаи, коечный фонд, запасы), не на данных
пациентов — приватность по построению (минимизация на уровне полей). Гео у региона
для логистики. Детерминированно.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class Region:
    region_id: str
    population: int = 0
    cases: List[int] = field(default_factory=list)   # недавние дневные активные случаи
    beds_available: int = 0
    oxygen_units: int = 0
    ppe_units: int = 0
    lat: Optional[float] = None
    lon: Optional[float] = None
    bed_rate: float = 0.05          # доля активных случаев, требующих койку
    oxygen_rate: float = 0.02

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Depot:
    depot_id: str
    stock: int = 0                  # запас ресурса (койки/кислород/СИЗ/вакцины)
    lat: Optional[float] = None
    lon: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


__all__ = ["Region", "Depot"]
