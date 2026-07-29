"""Изотоническая калибровка уверенности (Фаза 3, механизм B4).

Делает заявленную уверенность частотно верной: «78%» действительно сбывается в
78% случаев. Монотонная ступенчатая карта raw_conf→empirical_prob строится
алгоритмом PAVA (pool-adjacent-violators) по парам (уверенность, исход) из
леджера.

Модуль автономен и детерминирован. По решению об инвариантах он НЕ вшит в
горячий путь движка по умолчанию (порог V≥0 и решение неизменны); подключается
отдельно там, где нужна калиброванная уверенность, не трогая само решение.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence, Tuple


@dataclass
class IsotonicMap:
    """Монотонная ступенчатая карта уверенность→частота (узлы x возрастают)."""

    xs: List[float] = field(default_factory=list)
    ys: List[float] = field(default_factory=list)

    def apply(self, x: float) -> float:
        if not self.xs:
            return x
        if x <= self.xs[0]:
            return self.ys[0]
        if x >= self.xs[-1]:
            return self.ys[-1]
        # линейная интерполяция между соседними узлами
        for i in range(1, len(self.xs)):
            if x <= self.xs[i]:
                x0, x1 = self.xs[i - 1], self.xs[i]
                y0, y1 = self.ys[i - 1], self.ys[i]
                t = (x - x0) / (x1 - x0) if x1 > x0 else 0.0
                return y0 + t * (y1 - y0)
        return self.ys[-1]

    def to_dict(self) -> Dict[str, Any]:
        return {"xs": [round(x, 4) for x in self.xs],
                "ys": [round(y, 4) for y in self.ys]}


def fit_isotonic(confidences: Sequence[float],
                 outcomes: Sequence[float]) -> IsotonicMap:
    """PAVA: монотонно неубывающая калибровка уверенности по исходам.

    ``confidences`` — заявленная уверенность (0..1), ``outcomes`` — 0/1 факт.
    """
    pairs: List[Tuple[float, float]] = sorted(zip(confidences, outcomes),
                                              key=lambda p: p[0])
    if not pairs:
        return IsotonicMap()
    xs = [p[0] for p in pairs]
    # блоки PAVA: (сумма_y, вес)
    blocks: List[List[float]] = [[float(y), 1.0] for _, y in pairs]
    i = 0
    while i < len(blocks) - 1:
        avg_i = blocks[i][0] / blocks[i][1]
        avg_j = blocks[i + 1][0] / blocks[i + 1][1]
        if avg_i > avg_j:                 # нарушение монотонности → слить
            blocks[i][0] += blocks[i + 1][0]
            blocks[i][1] += blocks[i + 1][1]
            del blocks[i + 1]
            if i > 0:
                i -= 1
        else:
            i += 1
    # развернуть блоки обратно в поточечные значения y
    ys: List[float] = []
    bi = 0
    used = 0
    for _ in pairs:
        avg = blocks[bi][0] / blocks[bi][1]
        ys.append(avg)
        used += 1
        if used >= blocks[bi][1]:
            bi += 1
            used = 0
    return IsotonicMap(xs=xs, ys=ys)
