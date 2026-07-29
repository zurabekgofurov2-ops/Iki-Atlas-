"""Тесты кинетической онтологии: типы, инстансы, действия (write-back+симуляция),
лайндж версий, аудит-леджер, валидация связей, детерминизм id."""

import json
import os
import tempfile
import unittest
from pathlib import Path


def setUpModule():
    os.environ["IKI_DATA_DIR"] = tempfile.mkdtemp()
    os.environ["IKI_BRAIN"] = "1"


def _tmp() -> Path:
    return Path(tempfile.mkdtemp())


class _StubSim:
    """Лёгкий детерминированный симулятор вместо движка (быстро)."""
    def __call__(self, roots, meta=None):
        pc = float(roots.get("price_change", 0.0))
        rate = float(roots.get("central_bank.policy_rate", 0.0))
        y = max(0.0, min(1.0, 0.30 - 1.5 * pc - 0.5 * rate))
        return {"forecast_engine": round(y, 6), "forecast_integrated": round(y, 6),
                "consensus": 1 if pc < 0 else -1, "top_chain": "price → yes_rate"}


class TestSchema(unittest.TestCase):
    def test_object_identity_stable_version_changes(self):
        from iki.ontology.schema import ObjectInstance
        a = ObjectInstance("CreditMarket", "uz", {"policy_rate": 0.1})
        b = a.with_props({"policy_rate": 0.12})
        self.assertEqual(a.oid, b.oid)             # личность стабильна
        self.assertNotEqual(a.version, b.version)  # состояние — новая версия
        self.assertEqual(b.parent_version, a.version)

    def test_content_id_deterministic(self):
        from iki.ontology.schema import ObjectInstance
        x = ObjectInstance("Asset", "731", {"health_score": 90})
        y = ObjectInstance("Asset", "731", {"health_score": 90})
        self.assertEqual(x.oid, y.oid)
        self.assertEqual(x.version, y.version)


class TestKinetics(unittest.TestCase):
    def _onto(self):
        from iki.ontology.store import OntologyStore
        from iki.ontology.seed import build_seed_ontology
        return build_seed_ontology(store=OntologyStore(_tmp()), simulator=_StubSim())

    def test_update_forecast_writes_back_and_logs(self):
        onto = self._onto()
        mkt = onto.store.current_objects()
        oid = [o.oid for o in mkt.values() if o.type_key == "CreditMarket"
               and o.pk == "uz-consumer"][0]
        res = onto.apply_action("UpdateForecast", oid)
        obj = res["object"]
        self.assertIn("forecast_yes_rate", obj.props)      # прогноз записан в объект
        self.assertEqual(obj.props["health_score"],
                         round(obj.props["forecast_yes_rate"] * 100))
        self.assertEqual(res["effect"].action_key, "UpdateForecast")
        self.assertIn("forecast_yes_rate", res["diff"])    # диф зафиксирован
        # аудит-леджер содержит запись
        effs = onto.store.effects(oid)
        self.assertEqual(len(effs), 1)
        self.assertEqual(effs[0].after_version, obj.version)

    def test_raise_rate_then_forecast_propagates(self):
        onto = self._onto()
        oid = [o.oid for o in onto.store.current_objects().values()
               if o.pk == "uz-consumer"][0]
        base = onto.apply_action("UpdateForecast", oid)["object"].props["forecast_yes_rate"]
        onto.apply_action("RaiseRate", oid, {"delta": 0.05})   # write-back решения
        after = onto.apply_action("UpdateForecast", oid)["object"].props["forecast_yes_rate"]
        self.assertLess(after, base)         # ставка выше → прогноз «да» ниже
        # лайндж: несколько версий одного oid
        self.assertGreaterEqual(len(onto.store.history(oid)), 3)

    def test_optimize_portfolio_picks_option(self):
        onto = self._onto()
        pid = [o.oid for o in onto.store.current_objects().values()
               if o.type_key == "Portfolio"][0]
        res = onto.apply_action("OptimizePortfolio", pid)
        self.assertTrue(res["object"].props["chosen_option"])
        opts = res["sim"]["options"]
        self.assertEqual(len(opts), 3)       # Option 01/02/03
        # выбранная опция — с максимальным ожидаемым прогнозом
        self.assertEqual(res["object"].props["expected_forecast"],
                         max(o["expected_forecast"] for o in opts))

    def test_link_type_validation(self):
        onto = self._onto()
        cur = onto.store.current_objects()
        asset = [o for o in cur.values() if o.type_key == "Asset"][0]
        portfolio = [o for o in cur.values() if o.type_key == "Portfolio"][0]
        with self.assertRaises(ValueError):
            onto.link("Contains", asset, portfolio)   # Contains: Portfolio->CreditMarket

    def test_action_type_guard(self):
        onto = self._onto()
        pid = [o.oid for o in onto.store.current_objects().values()
               if o.type_key == "Portfolio"][0]
        with self.assertRaises(ValueError):
            onto.apply_action("UpdateForecast", pid)  # UpdateForecast — над CreditMarket

    def test_determinism_effect_id(self):
        from iki.ontology.store import OntologyStore
        from iki.ontology.seed import build_seed_ontology
        ids = []
        for _ in range(2):
            onto = build_seed_ontology(store=OntologyStore(_tmp()),
                                       simulator=_StubSim())
            oid = [o.oid for o in onto.store.current_objects().values()
                   if o.pk == "uz-consumer"][0]
            r = onto.apply_action("UpdateForecast", oid)
            ids.append((r["object"].version, r["effect"].eid))
        self.assertEqual(ids[0], ids[1])     # тот же вход → те же контент-id


class TestFlag(unittest.TestCase):
    def test_flag_default_off(self):
        from iki import config
        os.environ.pop("IKI_ONTOLOGY", None)
        self.assertFalse(config.ontology_default())


if __name__ == "__main__":
    unittest.main()
