"""Очистка грязных данных — инференс схемы, коэрция типов, дедуп, качество, PII.

«Грязные» = пропуски, кривые типы, мусор, дубли, разнобой. Конвейер приводит запись
к машинному виду, оценивает качество (доля валидных полей), метит PII и ставит
контент-id для дедупа и лайнджа. Потоково (по записи), детерминированно.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..wde.model import content_hash

_NUM = re.compile(r"^-?\d+(\.\d+)?$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PII_HINTS = ("email", "mail", "phone", "tel", "ssn", "passport", "inn", "iin",
              "card", "iban", "dob", "birth", "name", "fio", "address")
_GARBAGE = {"", "n/a", "na", "null", "none", "-", "—", "?", "#n/a", "nan"}


def infer_schema(samples: List[Dict[str, Any]]) -> Dict[str, str]:
    """Вывести тип каждого поля (number|bool|string) по мажоритарному голосу сэмпла."""
    votes: Dict[str, Counter] = {}
    for r in samples[:500]:
        if not isinstance(r, dict):
            continue
        for k, v in r.items():
            t = _type_of(v)
            if t:
                votes.setdefault(k, Counter())[t] += 1
    return {k: c.most_common(1)[0][0] for k, c in votes.items()}


def _type_of(v: Any) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in _GARBAGE:
        return None
    if isinstance(v, bool) or s in ("true", "false"):
        return "bool"
    if _NUM.match(s):
        return "number"
    return "string"


def _is_pii(field: str) -> bool:
    f = field.lower()
    return any(h in f for h in _PII_HINTS)


class Cleaner:
    """Очиститель под выведенную/заданную схему."""

    def __init__(self, schema: Dict[str, str],
                 pii_fields: Optional[set] = None,
                 key_field: str = ""):
        self.schema = schema
        self.pii = pii_fields if pii_fields is not None else {
            k for k in schema if _is_pii(k)}
        self.key_field = key_field

    def clean(self, raw: Dict[str, Any]) -> Tuple[Dict[str, Any], float, List[str]]:
        """Очистить запись → (машинный вид, качество 0..1, список проблем)."""
        # НЕ-dict запись не должна ронять весь приём (code-review #14)
        if not isinstance(raw, dict):
            return {"_qid": "q_" + content_hash([raw])[:16], "_quality": 0.0}, \
                   0.0, ["not_a_dict"]
        out: Dict[str, Any] = {}
        issues: List[str] = []
        valid = 0
        for k, t in self.schema.items():
            v = raw.get(k, None)
            s = None if v is None else str(v).strip()
            if s is None or s.lower() in _GARBAGE:
                issues.append(f"{k}:missing")
                continue
            if t == "number":
                if _NUM.match(s):
                    out[k] = float(s); valid += 1
                else:
                    issues.append(f"{k}:bad_number")
            elif t == "bool":
                if s.lower() in ("true", "false", "0", "1"):
                    out[k] = s.lower() in ("true", "1"); valid += 1
                else:
                    issues.append(f"{k}:bad_bool")
            else:
                out[k] = s; valid += 1
        # PASSTHROUGH: поля, отсутствующие в выведенной схеме (появились позже сэмпла),
        # НЕ теряются — сохраняем как строку (code-review #8). Озеро не минимизирует.
        passthrough = 0
        for k, v in raw.items():
            if k in self.schema or k.startswith("_"):
                continue
            s = None if v is None else str(v).strip()
            if s and s.lower() not in _GARBAGE:
                out[k] = s
                passthrough += 1
        # качество: доля валидных смапленных; при ПУСТОЙ схеме — по факту данных
        # (иначе passthrough-запись получала бы 0.0 и дропалась при min_quality>0, #18)
        if self.schema:
            quality = round(valid / len(self.schema), 4)
        else:
            quality = 1.0 if passthrough else 0.0
        out["_qid"] = "q_" + content_hash({k: v for k, v in out.items()
                                           if not k.startswith("_")})[:16]
        out["_quality"] = quality
        pii = [f for f in self.pii if f in out] + \
              [f for f in out if not f.startswith("_") and _is_pii(f)]
        if pii:
            out["_pii"] = sorted(set(pii))
        return out, quality, issues


def dedup_key(record: Dict[str, Any]) -> str:
    """Ключ дедупа — контент-id очищенной записи (без служебных полей качества)."""
    core = {k: v for k, v in record.items() if not k.startswith("_")}
    return content_hash(core)[:20]


__all__ = ["infer_schema", "Cleaner", "dedup_key"]
