"""Тесты тарифной системы, докупа, баланса и прав (ТЗ 7)."""

import unittest

from iki.accounts import (Account, AccountError, AccountManager, add_balance,
                          charge_report, check_entitlement)
from iki.tariffs import functions_for_tier, get_tier, list_tiers


class TestTariffTable(unittest.TestCase):

    def test_five_tiers(self):
        keys = {t["key"] for t in list_tiers()}
        self.assertEqual(keys, {"free", "basic", "premium", "tactical", "strategic"})

    def test_free_functions_subset(self):
        # бесплатный тариф — только функции 1, 2, 3, 6 (ТЗ 7.2)
        self.assertEqual(functions_for_tier("free"), {1, 2, 3, 6})
        self.assertEqual(functions_for_tier("premium"), {1, 2, 3, 4, 5, 6})

    def test_prices_and_limits(self):
        self.assertEqual(get_tier("basic").price_month_usd, 10.0)
        self.assertEqual(get_tier("premium").reports_included, 7)
        self.assertEqual(get_tier("strategic").price_month_usd, 1200.0)

    def test_balance_topup_is_half(self):
        for key in ("basic", "premium", "tactical", "strategic"):
            t = get_tier(key)
            self.assertAlmostEqual(t.topup_balance_usd, t.topup_standard_usd / 2.0)


class TestEntitlements(unittest.TestCase):

    def test_free_requires_verification(self):
        acc = Account("a", "free", "UZ", verified=False)
        e = check_entitlement(acc)
        self.assertFalse(e.allowed)

    def test_free_one_report_no_topup(self):
        acc = Account("a", "free", "UZ", verified=True)
        charge_report(acc)  # первый отчёт — в пределах лимита
        e = check_entitlement(acc)  # второй — недоступен
        self.assertFalse(e.allowed)
        self.assertFalse(e.requires_payment)

    def test_free_no_balance(self):
        acc = Account("a", "free", "UZ", verified=True)
        with self.assertRaises(AccountError):
            add_balance(acc, 10.0)

    def test_basic_topup_standard(self):
        acc = Account("a", "basic", "UZ")
        for _ in range(5):
            charge_report(acc)  # исчерпать включённый лимит
        e = check_entitlement(acc)
        self.assertTrue(e.allowed)
        self.assertTrue(e.requires_payment)
        self.assertEqual(e.price_usd, 3.0)

    def test_basic_balance_discount(self):
        acc = Account("a", "basic", "UZ")
        for _ in range(5):
            charge_report(acc)
        add_balance(acc, 10.0)
        e = charge_report(acc, use_balance=True)
        self.assertEqual(e.price_usd, 1.5)  # −50 %
        self.assertAlmostEqual(acc.prepaid_balance_usd, 8.5)

    def test_institutional_requires_ownership(self):
        acc = Account("a", "tactical", "UZ", ownership_verified=False)
        with self.assertRaises(AccountError):
            check_entitlement(acc)

    def test_manager_blocks_geo_on_create(self):
        from iki.geo import GeoBlockedError
        am = AccountManager()
        with self.assertRaises(GeoBlockedError):
            am.create("basic", "RU")


if __name__ == "__main__":
    unittest.main()
