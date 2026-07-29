"""Промышленность/логистика — предиктивное обслуживание и устойчивость цепочек, за флагом.

Риск отказа активов из телеметрии (с честной деградацией при неполноте данных),
дрейф поставщиков (сдвиг сроков/брака), сводная устойчивость цепочки. Снижает
простои и «горячие» перевозки. Детерминированно. Флаг ``IKI_INDUSTRY`` (по умолч. выкл).
"""

from __future__ import annotations

from .model import Asset, Supplier
from .predict import failure_risk, supplier_drift, resilience

__all__ = ["Asset", "Supplier", "failure_risk", "supplier_drift", "resilience"]
