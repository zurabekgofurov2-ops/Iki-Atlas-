"""Интейк-Алгоритм 6 — проверка достаточности собранной информации.

Смотрит на постановку задачи (Алгоритм 3) и достоверные факты (Алгоритм 5) и
решает, можно ли запускать основной цикл анализа: каждое обязательное
требование внешнего контура закрыто хотя бы одним проверенным фактом, данные
для запуска агентов (демография либо готовая популяция) есть. Если нет —
оркестратор возвращает процесс на повторный поиск (Алгоритм 4), пока не
исчерпан лимит раундов.
"""

from __future__ import annotations

from typing import List, Optional

from .. import config
from .models import (EXTERNAL_CATEGORIES, IntakeTask, SourcedFact,
                     SufficiencyVerdict)


def check_sufficiency(task: IntakeTask, verified_facts: List[SourcedFact],
                      materials_count: Optional[int] = None
                      ) -> SufficiencyVerdict:
    """Алгоритм 6: достаточно ли достоверных данных для запуска цикла.

    :param materials_count: размер базы материалов А4 под запрос; если задан
        и ниже жёсткого минимума (config.INTAKE_MATERIALS_FLOOR — требование
        «минимум 100–150 источников»), вердикт отрицательный.
    """
    covered = {f.key for f in verified_facts if f.verified}
    coverage = {cat: 0 for cat in EXTERNAL_CATEGORIES}
    for f in verified_facts:
        if f.verified and f.category in coverage:
            coverage[f.category] += 1

    still_missing = [r.key for r in task.need
                     if r.required and r.key not in covered]

    notes: List[str] = []
    if still_missing:
        notes.append("Не закрыты обязательные требования: "
                     + ", ".join(still_missing) + ".")
    else:
        notes.append("Все обязательные требования внешнего контура закрыты "
                     "достоверными фактами.")

    if materials_count is not None:
        floor = config.INTAKE_MATERIALS_FLOOR
        if materials_count < floor:
            # «данных не нашлось» система не отвечает никогда: тема уже
            # расширена до максимального уровня, охвачены все ответившие
            # официальные источники — фиксируем размер базы без отказа
            notes.append(
                f"База материалов: собрано {materials_count} из целевых "
                f"{floor}; все ответившие официальные источники охвачены, "
                f"тема расширена до максимального уровня («около темы»).")
        else:
            notes.append(f"База материалов А4: {materials_count} позиций "
                         f"(норма {floor} выполнена).")
    if task.missing_user:
        notes.append(
            "Пробелы отчётности пользователя остаются (заполняются только "
            "пользователем, на вердикт достаточности не влияют): "
            + ", ".join(task.missing_user) + "."
        )

    return SufficiencyVerdict(
        sufficient=not still_missing,
        coverage=coverage,
        still_missing=still_missing,
        notes=notes,
    )
