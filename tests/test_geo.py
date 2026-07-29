"""Тесты гео-ограничений (ТЗ 10.3)."""

import unittest

from iki.geo import (BLOCKED_COUNTRIES, SUPPORTED_COUNTRIES, GeoBlockedError,
                     UnknownGeographyError, get_geography, is_blocked,
                     is_supported)


class TestGeoRestrictions(unittest.TestCase):

    def test_blocked_countries(self):
        # Иран, Китай (вкл. HK/Макао), Россия — заблокированы (ТЗ 10.3)
        for code in ("IR", "CN", "HK", "MO", "RU"):
            self.assertTrue(is_blocked(code), code)

    def test_supported_countries(self):
        for code in ("UZ", "KZ", "TJ", "KG", "AZ", "GE"):
            self.assertTrue(is_supported(code), code)
            self.assertFalse(is_blocked(code), code)

    def test_market_analysis_open_for_any_country(self):
        # решение заказчика: страна АНАЛИЗА — любая; блокировка ТЗ 10.3
        # осталась только для географии клиентов (accounts)
        self.assertEqual(get_geography("RU").code, "RU")
        self.assertEqual(get_geography("cn").code, "CN")  # регистронезависимо
        self.assertTrue(is_blocked("RU"))  # клиентский гейт сохранён
        self.assertGreater(len(get_geography("US").regions), 5)

    def test_unknown_geo_raises(self):
        with self.assertRaises(UnknownGeographyError):
            get_geography("XX")  # несуществующий код страны

    def test_geo_profiles_have_regions(self):
        for code in SUPPORTED_COUNTRIES:
            geo = get_geography(code)
            self.assertTrue(geo.regions)
            self.assertGreater(geo.country_median_income(), 0)

    def test_no_overlap(self):
        self.assertFalse(set(SUPPORTED_COUNTRIES) & set(BLOCKED_COUNTRIES))


if __name__ == "__main__":
    unittest.main()
