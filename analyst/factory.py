"""Выбор реализации Analyst.

По умолчанию — детерминированный офлайн-режим (без ключа и токенов). Если задан
``ANTHROPIC_API_KEY`` и установлен пакет ``anthropic``, а режим не форсирован в
офлайн (``IKI_ANALYST=offline``), используется реальный Claude.
"""

from __future__ import annotations

import os
from typing import Optional

from .base import Analyst
from .offline import OfflineAnalyst


def get_analyst(mode: Optional[str] = None) -> Analyst:
    """Вернуть подходящую реализацию Analyst.

    :param mode: ``"offline"`` | ``"anthropic"`` | ``None`` (авто по окружению).
    """
    mode = (mode or os.environ.get("IKI_ANALYST", "auto")).lower()

    if mode == "offline":
        return OfflineAnalyst()

    if mode in ("anthropic", "auto"):
        has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
        if mode == "anthropic" or has_key:
            try:
                from .anthropic_client import AnthropicAnalyst

                return AnthropicAnalyst()
            except Exception:
                # пакет не установлен или ключ невалиден — тихая деградация
                if mode == "anthropic":
                    raise
    return OfflineAnalyst()
