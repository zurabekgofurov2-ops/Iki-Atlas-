"""Делает пакет `iki` и ядро-хаб `iki_core` импортируемыми при прогоне тестов
из этого каталога.

Без этого `python -m pytest tests` в `components/market-brain` падал на сборе:
`test_iki_core_bridge.py` импортирует `iki_core`, который лежит в корне
монорепозитория, а не в компоненте. Тесты «не запускались» ни у кого, кто просто
зашёл в папку и позвал pytest — приходилось вручную задавать PYTHONPATH.

pytest сам кладёт в `sys.path` каталог с conftest (то есть компонент), поэтому
здесь добавляется только корень монорепо.
"""

from __future__ import annotations

import sys
from pathlib import Path

_MONOREPO_ROOT = Path(__file__).resolve().parents[2]

if str(_MONOREPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_MONOREPO_ROOT))
