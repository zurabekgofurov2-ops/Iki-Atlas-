"""Интейк-Алгоритм 7 — нормализация: «разжевать» данные до машинного вида.

Превращает проверенные факты и данные пользователя в единый массив цифровых и
текстовых данных, понятный программе (``MachineInput``):

* проценты приводятся к долям (8.7 % → 0.087), суммы и курсы остаются числами;
* тексты складываются по стабильным ключам категорий ТЗ 3.2;
* по каждому значению сохраняется происхождение (источник, дата, единица);
* пробелы отчётности пользователя переносятся в ``gaps_flagged`` — их видит
  контроль качества ядра (Алгоритм 5 ядра, блок «полнота вводных»).

Выход ``MachineInput.to_external_contour()`` совместим с форматом Функции 1 —
дальше данные без изменений идут в основной цикл (Алгоритм 0 ядра и далее).
"""

from __future__ import annotations

from typing import Any, Dict, List

from .models import IntakeTask, MachineInput, SourcedFact

#: хвосты ключей, чьи значения выражены в процентах и приводятся к долям
_PCT_FIELDS = ("inflation_rate", "policy_rate", "money_supply",
               "gdp_growth_forecast", "margin")


def _is_pct(key: str) -> bool:
    return any(key.endswith(f) for f in _PCT_FIELDS)


def _to_number(value: Any) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    return float(value)


def normalize(task: IntakeTask, facts: List[SourcedFact],
              user_inputs: Dict[str, Any]) -> MachineInput:
    """Алгоритм 7: проверенные факты + вводные → машинные массивы данных."""
    mi = MachineInput(geo=task.geo, gaps_flagged=list(task.missing_user))

    # -- проверенные факты внешнего контура ---------------------------------
    for f in facts:
        if not f.verified:
            continue
        prov = {"source": f.source_name or f.source, "url": f.url,
                "published": f.published, "unit": f.unit}
        if isinstance(f.value, (int, float)) and not isinstance(f.value, bool):
            v = _to_number(f.value)
            if _is_pct(f.key):
                v = round(v / 100.0, 6)  # проценты → доли
                prov["unit"] = "доля (из %)"
            mi.numeric[f.key] = v
        else:
            mi.text[f.key] = str(f.value)
        mi.provenance[f.key] = prov

    # -- данные, уже имевшиеся до поиска (переопределения пользователя) ------
    for key, value in task.have.items():
        if key.startswith("user."):
            continue  # отчётность добавим ниже из user_inputs
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            v = _to_number(value)
            if _is_pct(key):
                v = round(v / 100.0, 6) if abs(v) > 1.5 else v
            mi.numeric.setdefault(key, v)
        else:
            mi.text.setdefault(key, str(value))
        mi.provenance.setdefault(key, {"source": "пользователь", "url": "",
                                       "published": "", "unit": ""})

    # -- отчётность пользователя (ТЗ 3.1) ------------------------------------
    for key, value in (user_inputs or {}).items():
        if value in (None, ""):
            continue
        mkey = f"user.{key}"
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            mi.numeric[mkey] = _to_number(value)
        else:
            mi.text[mkey] = str(value)
        mi.provenance[mkey] = {"source": "отчётность пользователя", "url": "",
                               "published": "", "unit": ""}

    # -- машинная сводка намерения (выход Алгоритма 1) ------------------------
    mg = task.machine_goal
    mi.numeric["query.direction"] = float(mg.get("direction", 0.0))
    mi.numeric["query.magnitude_pct"] = float(mg.get("magnitude_pct", 0.0))
    mi.text["query.intent"] = str(mg.get("intent", "assess"))
    mi.text["query.goal"] = task.goal
    if mg.get("product_ref"):
        mi.text["query.product_ref"] = str(mg["product_ref"])
    mi.provenance["query.intent"] = {"source": "интейк-Алгоритм 1", "url": "",
                                     "published": "", "unit": ""}

    return mi
