# -*- coding: utf-8 -*-
"""Проверка лицензии — первичная защита от копирования платформы.

Идея честнее и безопаснее, чем удалённое стирание файлов: скопированные
файлы Атласа сами по себе бесполезны, если платформа не стартует/не
продолжает работать без ДЕЙСТВУЮЩЕЙ лицензии, подтверждённой сервером
компании. Не нужен отдельный разрушительный канал «удалить всё» ради этой
цели — достаточно, чтобы копия не могла честно пройти проверку.

Три состояния статуса, не два — сетевой сбой («не достучались до сервера»)
НЕ РАВНО явному отзыву лицензии. Спутать их значило бы ронять продакшн
клиента при любом сетевом чихе — гораздо худший отказ, чем «лицензия
официально отозвана, платформа обязана остановиться».

Честная граница: сервер лицензий («мать», сервер компании) физически ещё не
существует нигде в этой кодовой базе. ``check_fn`` инъецируется — тот же
паттерн, что ``fetch_fn`` у остальных демонов платформы; заглушка по
умолчанию честно отвечает UNREACHABLE, а не выдумывает «всё в порядке»."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

VALID = "valid"
REVOKED = "revoked"
UNREACHABLE = "unreachable"


@dataclass
class LicenseStatus:
    state: str
    reason: str = ""
    checked_at: float = 0.0

    def to_dict(self):
        return {"state": self.state, "reason": self.reason, "checked_at": self.checked_at}


CheckFn = Callable[[str], LicenseStatus]


def no_transport_checker(license_key: str) -> LicenseStatus:
    return LicenseStatus(state=UNREACHABLE,
                         reason="сервер лицензий не настроен (нет транспорта)")


__all__ = ["LicenseStatus", "CheckFn", "no_transport_checker", "VALID", "REVOKED", "UNREACHABLE"]
