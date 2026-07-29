"""Аккаунты, гео-допуск и тарифные права (ТЗ разделы 7, 10.3).

Минимальный контур для MVP: гео-ограничения, лимиты отчётов по тарифу,
предоплаченный баланс и логика докупа. Полноценные регистрация/биллинг/KYC — вне
объёма MVP (демо-оболочка), но точки контроля заданы здесь.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, Optional

from .geo import GeoBlockedError, is_blocked
from .tariffs import INSTITUTIONAL_TIERS, get_tier


class AccountError(Exception):
    """Нарушение правил доступа/квоты/оплаты."""


@dataclass
class Account:
    id: str
    tier: str
    country_code: str
    verified: bool = False  # верификация аккаунта (нужна для free, ТЗ 7.2)
    verified_via: str = ""  # способ: google | telegram | yandex | whatsapp
    verified_subject: str = ""  # e-mail / телефон / telegram-логин
    ownership_verified: bool = False  # проверка структуры собственности (ТЗ 10.3)
    prepaid_balance_usd: float = 0.0  # предоплаченный баланс (не выводится, ТЗ 7.3)
    reports_used: int = 0  # использовано отчётов в текущем периоде
    period_start: float = field(default_factory=time.time)

    def to_dict(self) -> Dict:
        return {
            "id": self.id, "tier": self.tier, "country_code": self.country_code,
            "verified": self.verified, "verified_via": self.verified_via,
            "verified_subject": self.verified_subject,
            "ownership_verified": self.ownership_verified,
            "prepaid_balance_usd": round(self.prepaid_balance_usd, 2),
            "reports_used": self.reports_used,
        }


def check_geo_eligibility(country_code: str, tier: str) -> None:
    """Проверка гео-допуска (ТЗ 10.3). Бросает GeoBlockedError/AccountError.

    Иран/Китай/Россия (вкл. HK/Макао) не обслуживаются. Для институциональных
    тарифов дополнительно требуется проверка структуры собственности на признаки
    контроля из неподдерживаемых стран.
    """
    if is_blocked(country_code):
        raise GeoBlockedError(country_code)


def check_ownership(account: Account) -> None:
    if account.tier in INSTITUTIONAL_TIERS and not account.ownership_verified:
        raise AccountError(
            "Институциональный тариф требует проверки структуры собственности на "
            "признаки контроля из неподдерживаемых стран (ТЗ 10.3)."
        )


@dataclass
class Entitlement:
    allowed: bool
    reason: str
    requires_payment: bool = False
    price_usd: Optional[float] = None
    from_balance: bool = False


def check_entitlement(account: Account, use_balance: bool = False) -> Entitlement:
    """Может ли аккаунт запустить отчёт: лимит, free-логика, докуп/баланс (ТЗ 7)."""
    tier = get_tier(account.tier)

    # гео и собственность
    check_geo_eligibility(account.country_code, account.tier)
    check_ownership(account)

    # верификация для бесплатного тарифа (ТЗ 7.2)
    if tier.requires_verification and not account.verified:
        return Entitlement(False, "Бесплатный тариф требует верификации аккаунта "
                                  "(email/телефон, ТЗ 7.2).")

    # в пределах включённого лимита
    if account.reports_used < tier.reports_included:
        return Entitlement(True, "В пределах включённого лимита.")

    # лимит исчерпан — бесплатный тариф не имеет докупа (ТЗ 7.2)
    if not tier.topup_available:
        return Entitlement(
            False,
            "Лимит бесплатного тарифа исчерпан. Докуп и баланс недоступны — "
            "дождитесь сброса подписки или перейдите на Базовый (ТЗ 7.2).",
        )

    # докуп: стандартный либо с баланса (−50%)
    if use_balance and tier.balance_enabled:
        price = tier.topup_balance_usd or 0.0
        if account.prepaid_balance_usd < price:
            return Entitlement(False,
                               f"Недостаточно баланса: нужно ${price:.2f}, есть "
                               f"${account.prepaid_balance_usd:.2f}.",
                               requires_payment=True, price_usd=price, from_balance=True)
        return Entitlement(True, "Докуп с предоплаченного баланса (−50%).",
                           requires_payment=True, price_usd=price, from_balance=True)

    return Entitlement(True, "Стандартный докуп сверх лимита.",
                       requires_payment=True, price_usd=tier.topup_standard_usd)


def charge_report(account: Account, use_balance: bool = False) -> Entitlement:
    """Списать право/оплату за отчёт и инкрементировать счётчик."""
    ent = check_entitlement(account, use_balance)
    if not ent.allowed:
        raise AccountError(ent.reason)
    if ent.requires_payment and ent.from_balance and ent.price_usd:
        account.prepaid_balance_usd -= ent.price_usd
    account.reports_used += 1
    return ent


def add_balance(account: Account, amount_usd: float) -> float:
    """Пополнить предоплаченный баланс (не выводится обратно, ТЗ 7.3)."""
    if amount_usd <= 0:
        raise AccountError("Сумма пополнения должна быть положительной.")
    tier = get_tier(account.tier)
    if not tier.balance_enabled:
        raise AccountError("Предоплаченный баланс недоступен на этом тарифе (ТЗ 7.2).")
    account.prepaid_balance_usd += amount_usd
    return account.prepaid_balance_usd


class AccountManager:
    """Простой in-memory реестр аккаунтов (для MVP/демо)."""

    def __init__(self):
        self._accounts: Dict[str, Account] = {}

    def create(self, tier: str, country_code: str, verified: bool = False,
               ownership_verified: bool = False) -> Account:
        get_tier(tier)  # валидация тарифа
        check_geo_eligibility(country_code, tier)  # гейт при создании (ТЗ 10.3)
        acc = Account(
            id=uuid.uuid4().hex[:12], tier=tier,
            country_code=country_code.upper(),
            verified=verified, ownership_verified=ownership_verified,
        )
        self._accounts[acc.id] = acc
        return acc

    def get(self, account_id: str) -> Account:
        acc = self._accounts.get(account_id)
        if acc is None:
            raise AccountError(f"Аккаунт {account_id} не найден.")
        return acc
