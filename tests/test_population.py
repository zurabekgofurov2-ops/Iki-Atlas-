"""Тесты генерации популяции (Алгоритм 0) и библиотеки (ТЗ 4)."""

import os
import tempfile
import unittest

from iki.geo import get_geography
from iki.population.generator import generate_population
from iki.population.library import PopulationLibrary


class TestGeneration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.geo = get_geography("UZ")
        cls.pop = generate_population(cls.geo, 12000, seed=7)

    def test_size(self):
        self.assertEqual(len(self.pop), 12000)

    def test_marginals_region(self):
        # доля Ташкента близка к целевой 0.16 (±0.03)
        share = sum(1 for a in self.pop if a.region == "Tashkent") / len(self.pop)
        self.assertAlmostEqual(share, 0.16, delta=0.03)

    def test_marginals_religion(self):
        mus = sum(1 for a in self.pop if a.religion == "muslim") / len(self.pop)
        self.assertAlmostEqual(mus, self.geo.muslim_share, delta=0.03)

    def test_no_absurd_combinations(self):
        # нет предпринимателей младше 25 и нет несовершеннолетних
        self.assertEqual(sum(1 for a in self.pop if a.business_owner and a.age < 25), 0)
        self.assertEqual(sum(1 for a in self.pop if a.age < 18), 0)
        # доход строго положителен, риск-аверсия и религиозность в [0,1]
        for a in self.pop[:2000]:
            self.assertGreater(a.income, 0)
            self.assertGreaterEqual(a.risk_aversion, 0.0)
            self.assertLessEqual(a.risk_aversion, 1.0)
            self.assertGreaterEqual(a.observance, 0.0)
            self.assertLessEqual(a.observance, 1.0)

    def test_muslim_only_observance(self):
        # у немусульман observance = 0 (штраф за рибу не применяется)
        for a in self.pop:
            if a.religion != "muslim":
                self.assertEqual(a.observance, 0.0)

    def test_determinism(self):
        pop2 = generate_population(self.geo, 12000, seed=7)
        self.assertEqual([a.to_dict() for a in self.pop[:200]],
                         [a.to_dict() for a in pop2[:200]])

    def test_different_seed_differs(self):
        pop3 = generate_population(self.geo, 12000, seed=99)
        self.assertNotEqual([a.to_dict() for a in self.pop[:200]],
                            [a.to_dict() for a in pop3[:200]])


class TestLibrary(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.lib = PopulationLibrary(root=self.tmp)

    def test_generate_and_persist(self):
        n = self.lib.generate("UZ", 5000)
        self.assertEqual(n, 5000)
        self.assertTrue(self.lib.exists("UZ"))
        self.assertEqual(self.lib.count("UZ"), 5000)

    def test_reuse_subsample(self):
        self.lib.generate("UZ", 8000)
        # запрос меньшего размера переиспользует хранилище (не регенерирует)
        sub = self.lib.get("UZ", 3000)
        self.assertEqual(len(sub), 3000)
        self.assertEqual(self.lib.count("UZ"), 8000)  # хранилище не тронуто

    def test_grows_when_insufficient(self):
        self.lib.generate("UZ", 2000)
        got = self.lib.get("UZ", 5000)  # нужно больше — регенерирует суперсет
        self.assertEqual(len(got), 5000)
        self.assertGreaterEqual(self.lib.count("UZ"), 5000)

    def test_any_country_generation_allowed(self):
        # страна анализа — любая (решение заказчика)
        n = self.lib.generate("RU", 1000)
        self.assertEqual(n, 1000)


if __name__ == "__main__":
    unittest.main()
