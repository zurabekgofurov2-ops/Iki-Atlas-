# -*- coding: utf-8 -*-
"""Разрежённый нейродвижок Yahwe в Iki — «эффективный нейрон», с нуля, только stdlib.

Две идеи, обе биологически мотивированы и дают ИЗМЕРИМУЮ экономию операций:

* **Sparse fan-in.** Скрытый нейрон подключён не ко всем входам, а к ``fan_in``
  случайно выбранным (как у нейрона мозга — тысячи связей, не миллиарды). Проход
  скрытого слоя стоит ``n_hidden * fan_in``, а не ``n_hidden * n_in``.
* **k-WTA (k winners take all).** На каждый вход «срабатывает» лишь ``k`` самых
  активных нейронов из ``n_hidden``, остальные — ноль. Выходной слой и обучение
  трогают только активные → downstream-стоимость ``k * n_out`` вместо ``n_hidden * n_out``.

Метод ``flops()`` печатает счётчик операций рядом с плотным эквивалентом —
эффективность доказывается числом. Обучение — SGD, градиент течёт только сквозь
активные нейроны (разрежённый апдейт).

Статус в Iki: инструмент существует и протестирован, но НЕ включён в реальный
расчёт риска маршрутов — обучать его сейчас не на чем (нет реальных данных об
инцидентах). См. ``iki/routing/risk_model.py`` — там ``RiskModel`` требует явной
пометки, на каких данных обучена модель (синтетика/реальные исходы), прежде чем
её прогноз может попасть в отчёт о маршруте.
"""

from __future__ import annotations

import math
import random
from typing import Dict, List, Sequence, Tuple


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


class SparseNet:
    """Однослойная разрежённая сеть: sparse fan-in → k-WTA → линейный выход.

    Параметры
    ---------
    n_in : размер входного вектора признаков.
    n_hidden : число скрытых нейронов (может быть большим — они дёшевы).
    fan_in : сколько входов видит каждый скрытый нейрон (разрежённость связей).
    k_active : сколько нейронов «срабатывает» на вход (разрежённость активаций).
    n_out : размер выхода.
    out : ``"sigmoid"`` для целей в [0,1] (риск, вероятность) или ``"linear"``.
    """

    def __init__(self, n_in: int, *, n_hidden: int = 256, fan_in: int = 8,
                 k_active: int = 16, n_out: int = 1, out: str = "sigmoid",
                 seed: int = 7) -> None:
        if n_in < 1 or n_hidden < 1 or n_out < 1:
            raise ValueError("размеры сети должны быть положительными")
        self.rng = random.Random(seed)
        self.n_in = n_in
        self.n_hidden = n_hidden
        self.fan_in = max(1, min(fan_in, n_in))
        self.k = max(1, min(k_active, n_hidden))
        self.n_out = n_out
        self.out = out
        # разрежённые связи: у каждого скрытого нейрона свой набор входов
        self.idx: List[List[int]] = [
            self.rng.sample(range(n_in), self.fan_in) for _ in range(n_hidden)]
        s = 1.0 / math.sqrt(self.fan_in)
        self.w: List[List[float]] = [
            [self.rng.uniform(-s, s) for _ in range(self.fan_in)]
            for _ in range(n_hidden)]
        self.b: List[float] = [0.0] * n_hidden
        so = 1.0 / math.sqrt(self.k)
        self.wout: List[List[float]] = [
            [self.rng.uniform(-so, so) for _ in range(n_hidden)]
            for _ in range(n_out)]
        self.bout: List[float] = [0.0] * n_out

    # -- прямой проход ----------------------------------------------------
    def _hidden(self, x: Sequence[float]) -> Dict[int, float]:
        """Активные нейроны как разрежённый словарь {индекс: активация>0}."""
        pre = [0.0] * self.n_hidden
        for h in range(self.n_hidden):
            idx, wh = self.idx[h], self.w[h]
            acc = self.b[h]
            for t in range(self.fan_in):
                acc += wh[t] * x[idx[t]]
            pre[h] = acc
        # k победителей по величине активации, затем ReLU (берём только >0)
        winners = sorted(range(self.n_hidden), key=lambda h: pre[h],
                         reverse=True)[:self.k]
        return {h: pre[h] for h in winners if pre[h] > 0.0}

    def _out(self, act: Dict[int, float]) -> List[float]:
        ys: List[float] = []
        for o in range(self.n_out):
            wo = self.wout[o]
            z = self.bout[o] + sum(wo[h] * a for h, a in act.items())
            ys.append(_sigmoid(z) if self.out == "sigmoid" else z)
        return ys

    def predict(self, x: Sequence[float]) -> List[float]:
        return self._out(self._hidden(x))

    def predict1(self, x: Sequence[float]) -> float:
        """Удобство для n_out==1."""
        return self.predict(x)[0]

    # -- обучение (SGD, разрежённый градиент) -----------------------------
    def train_step(self, x: Sequence[float], target: Sequence[float],
                   lr: float = 0.05) -> float:
        act = self._hidden(x)
        y = self._out(act)
        # градиент по предвыходу с учётом сигмоиды и MSE-потери
        loss = 0.0
        dz: List[float] = []
        for o in range(self.n_out):
            err = y[o] - target[o]
            loss += err * err
            g = err * (y[o] * (1.0 - y[o])) if self.out == "sigmoid" else err
            dz.append(g)
        # обновляем выходной слой (только по активным нейронам) и копим сигнал в скрытый
        d_act: Dict[int, float] = {h: 0.0 for h in act}
        for o in range(self.n_out):
            g = dz[o]
            wo = self.wout[o]
            for h, a in act.items():
                d_act[h] += g * wo[h]
                wo[h] -= lr * g * a
            self.bout[o] -= lr * g
        # обновляем разрежённые связи только активных нейронов (ReLU-производная=1)
        for h, dah in d_act.items():
            if dah == 0.0:
                continue
            idx, wh = self.idx[h], self.w[h]
            for t in range(self.fan_in):
                wh[t] -= lr * dah * x[idx[t]]
            self.b[h] -= lr * dah
        return loss

    def fit(self, X: Sequence[Sequence[float]], Y: Sequence[Sequence[float]],
            *, epochs: int = 40, lr: float = 0.05, shuffle: bool = True) -> List[float]:
        """Обучить на выборке; вернуть среднюю потерю по эпохам (для контроля)."""
        n = len(X)
        order = list(range(n))
        hist: List[float] = []
        for _ in range(epochs):
            if shuffle:
                self.rng.shuffle(order)
            tot = 0.0
            for i in order:
                tot += self.train_step(X[i], Y[i], lr=lr)
            hist.append(tot / max(1, n))
        return hist

    # -- учёт эффективности ----------------------------------------------
    def flops(self) -> Dict[str, float]:
        """Операции (умножения-сложения) прямого прохода: разрежённо vs плотно.

        Плотный эквивалент — та же ширина, но полные связи и все нейроны активны.
        ``ratio`` = во сколько раз меньше операций у разрежённой сети.
        """
        sparse = self.n_hidden * self.fan_in + self.k * self.n_out
        dense = self.n_hidden * self.n_in + self.n_hidden * self.n_out
        return {"sparse": float(sparse), "dense": float(dense),
                "ratio": dense / sparse if sparse else float("inf"),
                "active_neurons": float(self.k), "total_neurons": float(self.n_hidden)}


__all__ = ["SparseNet"]
