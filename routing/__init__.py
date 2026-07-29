# -*- coding: utf-8 -*-
"""Безопасная маршрутизация гражданских — доменная модель «доставка/эвакуация».

Бывший отдельный проект Yahwe, вплетённый в платформу как доменная модель под
оркестратор. На вопрос «как безопаснее доставить груз из А в Б» или «как вывести
людей из зоны Х» отвечает РЕАЛЬНЫМ расчётом самого живучего маршрута (обход
опасных участков) + запасные пути, а не рассуждением.

Данные о рисках на маршрутах — из открытых источников сейчас; из закрытых
(спутник/разведка) — когда подключат по контракту через суверенный контур.
"""

from .graph import (Edge, Network, Node, network_from_dict, sample_network)
from .engine import (balanced_path, fastest_path, k_safe_routes,
                     plan_safe_delivery, route_report, safest_path)
from .risk_model import RiskModel, default_risk_model
from .sparse_net import SparseNet

__all__ = [
    "Edge", "Network", "Node", "network_from_dict", "sample_network",
    "balanced_path", "fastest_path", "k_safe_routes", "plan_safe_delivery",
    "route_report", "safest_path",
    "RiskModel", "SparseNet", "default_risk_model",
]
