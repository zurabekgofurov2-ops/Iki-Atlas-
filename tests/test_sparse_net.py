# -*- coding: utf-8 -*-
"""Разрежённый нейродвижок (Yahwe в Iki): разрежённость, эффективность, обучаемость.

Сам движок дремлет (не подключён к реальному расчёту риска — обучать не на чем),
но должен быть корректен и протестирован, чтобы включение было делом конфигурации
в день, когда появятся реальные размеченные данные. См. iki/routing/risk_model.py.
"""

from __future__ import annotations

import math
import random

from iki.routing import SparseNet


def test_kwta_activates_at_most_k():
    net = SparseNet(20, n_hidden=100, fan_in=5, k_active=8, seed=1)
    x = [random.Random(0).random() for _ in range(20)]
    act = net._hidden(x)
    assert len(act) <= net.k                    # срабатывает не больше k нейронов
    assert all(v > 0 for v in act.values())     # активны только положительные (ReLU)


def test_flops_sparse_cheaper_than_dense():
    net = SparseNet(64, n_hidden=512, fan_in=6, k_active=12, n_out=1)
    f = net.flops()
    assert f["sparse"] < f["dense"]
    assert f["ratio"] > 3.0                     # на высокоразмерном входе выигрыш заметен


def test_sigmoid_output_in_unit_interval():
    net = SparseNet(10, out="sigmoid", seed=3)
    y = net.predict([random.Random(2).random() for _ in range(10)])
    assert 0.0 <= y[0] <= 1.0


def test_learns_a_rule_loss_drops():
    """Сеть выучивает нелинейное правило: потеря падает, ошибка мала."""
    rng = random.Random(4)

    def rule(x):
        z = 2.5 * x[0] - 1.5 * x[1] + 2.0 * x[0] * x[2] - 0.8
        return 1.0 / (1.0 + math.exp(-z))

    X = [[rng.random() for _ in range(8)] for _ in range(800)]
    Y = [[rule(x)] for x in X]
    net = SparseNet(8, n_hidden=128, fan_in=4, k_active=10, n_out=1, seed=5)
    hist = net.fit(X, Y, epochs=50, lr=0.2)
    assert hist[-1] < hist[0] * 0.5             # потеря упала минимум вдвое
    Xte = [[rng.random() for _ in range(8)] for _ in range(200)]
    mae = sum(abs(net.predict1(x) - rule(x)) for x in Xte) / len(Xte)
    assert mae < 0.12                            # предсказывает риск прилично


def test_deterministic_with_seed():
    a = SparseNet(12, seed=42)
    b = SparseNet(12, seed=42)
    x = [random.Random(9).random() for _ in range(12)]
    assert a.predict(x) == b.predict(x)          # тот же seed → тот же результат
