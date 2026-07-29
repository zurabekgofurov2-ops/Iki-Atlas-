"""Слой Decision Intelligence платформы Iki.

Здесь живут долговечные сущности «принятия решений», в отличие от эфемерного
``Report`` (TTL 48 ч):

* :mod:`iki.decision.model` — плоские dataclasses ``Decision`` / ``Option`` /
  ``OutcomeForecast`` и записи леджера ``ForecastRecord`` / ``OutcomeRecord``;
* :mod:`iki.decision.store` — append-only NDJSON-хранилище (леджер прогнозов и
  фактов) в ``config.decisions_dir()``, вне механизма удаления отчётов.

Фаза 0 (безопасный фундамент): всё аддитивно и активируется флагом
``decision_mode``; при выключенном флаге поведение платформы не меняется.
"""

from __future__ import annotations
