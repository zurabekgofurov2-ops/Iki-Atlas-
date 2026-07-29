"""Коннекторы WDE — пакет интерфейсов и реализаций доступа к источникам.

:mod:`base` — Connector SDK (интерфейс + generic HTTP-коннектор, сеть
инъектируется). :mod:`manager` — ConnectorManager (реестр, ретраи с
экспоненциальным backoff, метрики).
"""

from __future__ import annotations
