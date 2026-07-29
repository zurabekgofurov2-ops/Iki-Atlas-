"""Выученные приоры калибровки — версионированные и иммутабельные (Фаза 3).

Ключ к сохранению детерминизма при самообучении: **обучение отделено от
инференса**. Тренер публикует новую иммутабельную версию приоров и двигает
указатель ACTIVE; инференс в начале прогона ПИНИТ версию (``load_active``) и до
конца прогона не видит параллельную публикацию. Тот же вход + та же
запинённая версия → тот же выход.

``LearnedPriors.neutral()`` — тождество (нулевые поправки): при пустой истории
поведение калибровки байт-в-байт совпадает с текущим.

Хранилище — рядом с леджером (``config.decisions_dir()``): журнал версий
``{GEO}.{product}.priors.ndjson`` (append-only, откат возможен) + текстовый
указатель ``{GEO}.{product}.priors.ACTIVE`` (атомарная замена tmp+os.replace).
Только тренер пишет; инференс читает.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import config


@dataclass
class LearnedPriors:
    """Иммутабельная версия выученных поправок коэффициентов движка."""

    geo: str
    product_ref: str
    base_shift: float = 0.0        # аддитивная поправка a0 (снятие смещения)
    price_mult: float = 1.0        # множитель kappa_p
    risk_mult: float = 1.0         # множитель kappa_r
    confidence_temp: float = 1.0   # температура калибровки уверенности (Слой B)
    n_reconciled: int = 0          # сколько пар прогноз↔факт участвовало
    lambda_used: float = 0.0       # доверие сырой оценке (EB)
    drift: Dict[str, Any] = field(default_factory=dict)
    model_version: str = "neutral"
    created_at: float = 0.0

    @staticmethod
    def neutral(geo: str = "", product_ref: str = "") -> "LearnedPriors":
        return LearnedPriors(geo=geo, product_ref=product_ref)

    @property
    def is_neutral(self) -> bool:
        return (self.base_shift == 0.0 and self.price_mult == 1.0
                and self.risk_mult == 1.0 and self.confidence_temp == 1.0)

    def with_version(self) -> "LearnedPriors":
        """Проставить детерминированную версию (счётчик исходов + хэш поправок)."""
        payload = {
            "geo": self.geo, "product_ref": self.product_ref,
            "base_shift": round(self.base_shift, 6),
            "price_mult": round(self.price_mult, 6),
            "risk_mult": round(self.risk_mult, 6),
            "confidence_temp": round(self.confidence_temp, 6),
            "n": self.n_reconciled,
        }
        h = hashlib.md5(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:8]
        self.model_version = f"v{self.n_reconciled}-{h}"
        return self

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "LearnedPriors":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


class LearnedStore:
    """Хранилище версий выученных приоров по (гео, продукт)."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.decisions_dir()

    def _stem(self, geo: str, product_ref: str) -> str:
        return f"{geo.upper()}.{product_ref}"

    def _journal(self, geo: str, product_ref: str) -> Path:
        return self.root / f"{self._stem(geo, product_ref)}.priors.ndjson"

    def _active_ptr(self, geo: str, product_ref: str) -> Path:
        return self.root / f"{self._stem(geo, product_ref)}.priors.ACTIVE"

    def publish(self, priors: LearnedPriors) -> str:
        """Опубликовать новую версию (append в журнал) и сделать её активной."""
        if not priors.model_version or priors.model_version == "neutral":
            priors.with_version()
        self.root.mkdir(parents=True, exist_ok=True)
        line = json.dumps(priors.to_dict(), ensure_ascii=False, separators=(",", ":"))
        with self._journal(priors.geo, priors.product_ref).open(
                "a", encoding="utf-8") as f:
            f.write(line + "\n")
        self._set_active(priors.geo, priors.product_ref, priors.model_version)
        return priors.model_version

    def _set_active(self, geo: str, product_ref: str, version: str) -> None:
        ptr = self._active_ptr(geo, product_ref)
        ptr.parent.mkdir(parents=True, exist_ok=True)
        tmp = ptr.with_suffix(".ACTIVE.tmp")
        tmp.write_text(version, encoding="utf-8")
        os.replace(tmp, ptr)              # атомарная публикация указателя

    def _all_versions(self, geo: str, product_ref: str) -> List[LearnedPriors]:
        jp = self._journal(geo, product_ref)
        if not jp.exists():
            return []
        out = []
        for line in jp.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(LearnedPriors.from_dict(json.loads(line)))
                except json.JSONDecodeError:
                    continue
        return out

    def load_version(self, geo: str, product_ref: str,
                     version: str) -> Optional[LearnedPriors]:
        for p in self._all_versions(geo, product_ref):
            if p.model_version == version:
                return p
        return None

    def active_version(self, geo: str, product_ref: str) -> str:
        ptr = self._active_ptr(geo, product_ref)
        if ptr.exists():
            return ptr.read_text(encoding="utf-8").strip()
        return "neutral"

    def load_active(self, geo: str, product_ref: str) -> LearnedPriors:
        """Активные приоры (или нейтральные, если ничего не опубликовано).

        Именно эту версию инференс пинит на весь прогон.
        """
        v = self.active_version(geo, product_ref)
        if v and v != "neutral":
            p = self.load_version(geo, product_ref, v)
            if p is not None:
                return p
        return LearnedPriors.neutral(geo, product_ref)
