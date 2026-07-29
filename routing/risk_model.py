# -*- coding: utf-8 -*-
"""Подключение модели риска (SparseNet) к движку маршрутизации — РАБОЧЕЕ с запуска.

``RiskModel`` — обёртка над обученной моделью (``SparseNet`` или любая с
``predict1``), которая ЗАСТАВЛЯЕТ указать ``trained_on``: на чём она обучена
("synthetic_demo" сейчас, честное имя реального набора — когда он появится). Это
не даёт модели попасть в отчёт под видом настоящего прогноза без подписи:
``plan_safe_delivery`` всегда пишет ``risk_source`` в вывод.

``default_risk_model()`` обучает и возвращает такую модель СРАЗУ, при вызове —
доступна с первого запуска платформы, ничего не ждёт. Пока нет реальных данных
об инцидентах, обучающее правило синтетическое (длиннее участок и ниже пропускная
способность → выше учебный риск), поэтому подпись честно говорит "synthetic_demo".
Когда появятся реальные данные — здесь же появится модель, обученная на них,
остальной движок (API/UI/оркестратор) не меняется ни строкой."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Callable, Protocol, Sequence

from .graph import Edge, Network


class _Predictor(Protocol):
    def predict1(self, x: Sequence[float]) -> float: ...


@dataclass
class RiskModel:
    model: _Predictor
    trained_on: str
    feature_fn: Callable[[Edge], Sequence[float]]

    def __post_init__(self) -> None:
        if not self.trained_on.strip():
            raise ValueError(
                "RiskModel требует непустой trained_on — на каких данных обучена "
                "модель (например 'synthetic_demo' или 'real_incidents_2026'), "
                "иначе прогноз нельзя честно подписать в отчёте о маршруте")

    def label(self) -> str:
        return f"model:{self.trained_on}"

    def apply(self, network: Network) -> None:
        """Заменить ``risk`` на прогноз модели по всем рёбрам сети (in-place)."""
        for edges in network.adj.values():
            for e in edges:
                e.risk = float(self.model.predict1(self.feature_fn(e)))


def _edge_features(e: Edge) -> Sequence[float]:
    return [e.dist / 100.0, math.log1p(e.capacity) / 25.0]


def default_risk_model(seed: int = 7) -> RiskModel:
    """Готовая, уже обученная модель — оценка риска работает с момента запуска.

    Учится на синтетическом правиле сейчас (нет иного выбора без реальных
    инцидентов); замена на модель, обученную на реальных данных, — вопрос
    конфигурации (``trained_on=...``), а не переписывания движка."""
    from .sparse_net import SparseNet

    rng = random.Random(seed)
    X, Y = [], []
    for _ in range(600):
        dist_n = rng.uniform(0.1, 1.2)
        cap_n = rng.uniform(0.0, 1.0)
        z = 3.0 * dist_n - 2.0 * cap_n - 1.2
        X.append([dist_n, cap_n])
        Y.append([1.0 / (1.0 + math.exp(-z))])
    net = SparseNet(2, n_hidden=64, fan_in=2, k_active=8, n_out=1, seed=seed)
    net.fit(X, Y, epochs=80, lr=0.2)
    return RiskModel(model=net, trained_on="synthetic_demo", feature_fn=_edge_features)


__all__ = ["RiskModel", "default_risk_model"]
