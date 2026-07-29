"""Проверка СОБСТВЕННЫХ контрагентов клиента — узкий бизнес-safe слой.

За флагом ``IKI_PARTNER_CHECK`` (см. :func:`iki.config.partner_check_default`).
Это НЕ движок типологий ``iki.integrity.typologies`` из канонического
iki-platform — тот пакет часть надзорного контура Метатрона и в этот форк не
переносился (см. README форка). Здесь — самостоятельный, гораздо более узкий
модуль: только контрагенты по собственным договорам клиента, только
структурные проверки (смена бенефициара, общие связанные лица между СВОИМИ
же контрагентами) — без открытого скана по произвольному лицу, без вердиктов.
Каждый флаг — наводка с основанием, поле «виновен» отсутствует принципиально.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config


@dataclass
class Partner:
    partner_id: str
    name: str
    kind: str                          # "Партнёр" | "Поставщик" | "Контрагент"
    contract_ref: str = ""
    beneficiary: str = ""
    prior_beneficiary: str = ""        # непусто -> смена зафиксирована
    related_entities: List[str] = field(default_factory=list)
    created_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {"partner_id": self.partner_id, "name": self.name, "kind": self.kind,
                "contract_ref": self.contract_ref, "beneficiary": self.beneficiary,
                "prior_beneficiary": self.prior_beneficiary,
                "related_entities": self.related_entities,
                "created_at": self.created_at}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Partner":
        return cls(partner_id=d["partner_id"], name=d["name"], kind=d.get("kind", "Контрагент"),
                   contract_ref=d.get("contract_ref", ""),
                   beneficiary=d.get("beneficiary", ""),
                   prior_beneficiary=d.get("prior_beneficiary", ""),
                   related_entities=list(d.get("related_entities", [])),
                   created_at=d.get("created_at", 0.0))


def check_flags(partner: Partner, all_partners: List[Partner]) -> List[str]:
    """Структурные наводки — ничего не выведено из внешних данных, только то,
    что явно занесено в собственную запись контрагента."""
    flags: List[str] = []
    if partner.prior_beneficiary and partner.prior_beneficiary != partner.beneficiary:
        flags.append("смена бенефициара")
    shared = 0
    mine = set(partner.related_entities)
    if mine:
        for other in all_partners:
            if other.partner_id == partner.partner_id:
                continue
            if mine & set(other.related_entities):
                shared += 1
    if shared:
        flags.append(f"связь с {shared} контрагент{'ом' if shared == 1 else 'ами'} в вашем реестре")
    return flags


class PartnerStore:
    """Append-only NDJSON реестр контрагентов клиента (тот же стиль, что
    ``api/users.py``/``decision/store.py``)."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else (config.data_dir() / "partners")
        self._path = self.root / "partners.ndjson"
        self._by_id: Dict[str, Partner] = {}
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        with self._path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                self._by_id[d["partner_id"]] = Partner.from_dict(d)

    def _append(self, p: Partner) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(p.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")

    def create(self, name: str, kind: str, contract_ref: str = "",
              beneficiary: str = "", prior_beneficiary: str = "",
              related_entities: Optional[List[str]] = None,
              now: Optional[float] = None) -> Partner:
        p = Partner(partner_id=uuid.uuid4().hex[:14], name=name, kind=kind,
                   contract_ref=contract_ref, beneficiary=beneficiary,
                   prior_beneficiary=prior_beneficiary,
                   related_entities=list(related_entities or []),
                   created_at=now if now is not None else time.time())
        self._append(p)
        self._by_id[p.partner_id] = p
        return p

    def all(self) -> List[Partner]:
        return sorted(self._by_id.values(), key=lambda p: p.created_at)


__all__ = ["Partner", "PartnerStore", "check_flags"]
