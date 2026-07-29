"""Тесты слоя интеграций: governance (согласие/ToS/минимизация/PII), приём,
проекция в wde-записи и объекты онтологии, провенанс, детерминизм id."""

import os
import tempfile
import unittest
from pathlib import Path


def setUpModule():
    os.environ["IKI_DATA_DIR"] = tempfile.mkdtemp()


def _tmp() -> Path:
    return Path(tempfile.mkdtemp())


class _StubSim:
    """Лёгкий детерминированный симулятор (без движка) — для конвейерных тестов."""
    def __call__(self, roots, meta=None):
        pc = float(roots.get("price_change", 0.0))
        rate = float(roots.get("central_bank.policy_rate", 0.0))
        y = max(0.0, min(1.0, 0.30 - 1.5 * pc - 0.5 * rate))
        return {"forecast_engine": round(y, 6), "forecast_integrated": round(y, 6),
                "consensus": 1 if pc < 0 else -1}


def _binding(granted=True, allowed=(), enabled=True, platform="memory"):
    from iki.integrations.schema import (IntegrationBinding, ConsentScope,
                                         FieldMapping)
    consent = ConsentScope(client_id="acme", purpose="кредитный скоринг",
                           lawful_basis="contract", granted=granted,
                           allowed_categories=allowed)
    fmap = [
        FieldMapping("customer_id", "pk", category="general"),
        FieldMapping("region", "region", category="general"),
        FieldMapping("balance", "balance", category="financial",
                     transform="to_number"),
        FieldMapping("email", "email", is_pii=True, category="contact"),
    ]
    return IntegrationBinding(client_id="acme", platform_key=platform,
                              credentials_ref="vault://acme/memory",
                              consent=consent, field_map=fmap,
                              target_object_type="Customer", pk_field="pk",
                              endpoint="customers")


_ROWS = [
    {"customer_id": "c1", "region": "JP-14", "balance": "1500", "email": "a@x.io",
     "secret_ssn": "999-99-9999"},   # немапленное поле — НЕ должно приниматься
    {"customer_id": "c2", "region": "JP-02", "balance": "800", "email": "b@x.io"},
]


class TestGovernance(unittest.TestCase):
    def test_consent_gate_blocks_without_grant(self):
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        rep = hub.sync(_binding(granted=False), _ROWS)
        self.assertEqual(rep.accepted, 0)
        self.assertIn("consent_not_granted", rep.reasons)

    def test_tos_gate_blocks_banned_platform(self):
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        from iki.integrations.directory import register_platform
        from iki.integrations.schema import Platform
        register_platform(Platform("banned_saas", "Banned", "saas", "memory",
                                    tos_allows_automated=False))
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        rep = hub.sync(_binding(platform="banned_saas"), _ROWS)
        self.assertEqual(rep.accepted, 0)
        self.assertIn("tos_forbids_automated", rep.reasons)

    def test_data_minimization_drops_unmapped(self):
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        rep = hub.sync(_binding(), _ROWS)
        self.assertEqual(rep.accepted, 2)
        props = rep.records[0].props
        self.assertNotIn("secret_ssn", props)          # немапленное отброшено
        self.assertEqual(set(props), {"pk", "region", "balance", "email"})
        self.assertEqual(props["balance"], 1500.0)      # transform to_number

    def test_pii_tagged(self):
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        rep = hub.sync(_binding(), _ROWS)
        self.assertIn("email", rep.records[0].pii_fields)
        self.assertIn("email", rep.pii_fields_seen)

    def test_category_restriction(self):
        # согласие разрешает только general/financial → contact(email) не берётся
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        rep = hub.sync(_binding(allowed=("general", "financial")), _ROWS)
        self.assertNotIn("email", rep.records[0].props)   # категория contact вне согласия
        self.assertEqual(rep.records[0].pii_fields, [])


class TestProjection(unittest.TestCase):
    def test_to_world_records_carry_provenance(self):
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        rep = hub.sync(_binding(), _ROWS)
        recs = hub.to_world_records(rep)
        self.assertEqual(len(recs), 2)
        self.assertEqual(recs[0].source_key, "memory")   # провенанс платформы
        self.assertEqual(recs[0].kind, "entity")

    def test_to_ontology_objects(self):
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        from iki.ontology.kinetic import Ontology
        from iki.ontology.store import OntologyStore
        from iki.ontology.schema import ObjectType, PropertySpec as P
        onto = Ontology(store=OntologyStore(_tmp()))
        onto.register_object_type(ObjectType("Customer", "Клиент", properties=(
            P("pk", "string", required=True), P("region", "string"),
            P("balance", "number"), P("email", "string"))))
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        rep = hub.sync(_binding(), _ROWS)
        objs = hub.to_ontology_objects(rep, onto, "Customer", pk_field="pk")
        self.assertEqual(len(objs), 2)
        cur = onto.store.current_objects()
        self.assertEqual(len(cur), 2)
        self.assertEqual(objs[0].props["balance"], 1500.0)

    def test_ingest_ledger_and_determinism(self):
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        s = IntegrationStore(_tmp())
        hub = IntegrationHub(store=s, clock=lambda: 1.0)
        b = _binding()
        r1 = hub.sync(b, _ROWS)
        # леджер приёма записан
        self.assertEqual(len(s.ingest_log(b.binding_id)), 2)
        # тот же вход → те же контент-id записей
        hub2 = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        r2 = hub2.sync(b, _ROWS)
        self.assertEqual([x.rid for x in r1.records], [x.rid for x in r2.records])


class TestPipeline(unittest.TestCase):
    """Часть 3: приём → объекты онтологии → авто-UpdateForecast (стаб-симулятор)."""

    def _market_binding(self):
        from iki.integrations.schema import (IntegrationBinding, ConsentScope,
                                             FieldMapping)
        consent = ConsentScope("acme", "прогноз рынка", "contract", granted=True)
        fmap = [
            FieldMapping("market_id", "pk"), FieldMapping("geo", "geo"),
            FieldMapping("product", "product_ref"),
            FieldMapping("price_change", "price_change", transform="to_number"),
            FieldMapping("inflation", "inflation", transform="to_number"),
            FieldMapping("policy_rate", "policy_rate", transform="to_number"),
        ]
        return IntegrationBinding("acme", "webhook", "push", consent,
                                  field_map=fmap, target_object_type="CreditMarket",
                                  pk_field="pk", endpoint="push")

    def test_ingest_triggers_forecast_writeback(self):
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        from iki.integrations.pipeline import IngestPipeline
        from iki.ontology.kinetic import Ontology
        from iki.ontology.store import OntologyStore
        from iki.ontology.seed import register_types
        onto = register_types(Ontology(store=OntologyStore(_tmp()),
                                       simulator=_StubSim()))
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        pipe = IngestPipeline(hub, onto, simulator=_StubSim())
        rows = [{"market_id": "uz-cc", "geo": "UZ", "product": "consumer_credit",
                 "price_change": "0.0", "inflation": "0.12", "policy_rate": "0.1"}]
        out = pipe.run(self._market_binding(), rows, auto_action="UpdateForecast")
        self.assertEqual(out["ingest"]["accepted"], 1)
        self.assertEqual(len(out["forecasts"]), 1)
        fc = out["forecasts"][0]
        self.assertIsNotNone(fc["forecast_yes_rate"])       # прогноз посчитан
        self.assertIn("forecast_yes_rate", fc["diff"])      # записан в объект
        # объект в онтологии несёт прогноз
        obj = onto.store.get(fc["oid"])
        self.assertEqual(obj.props["forecast_yes_rate"], fc["forecast_yes_rate"])

    def test_no_auto_action_leaves_objects_unforecasted(self):
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        from iki.integrations.pipeline import IngestPipeline
        from iki.ontology.kinetic import Ontology
        from iki.ontology.store import OntologyStore
        from iki.ontology.seed import register_types
        onto = register_types(Ontology(store=OntologyStore(_tmp())))
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        pipe = IngestPipeline(hub, onto)
        rows = [{"market_id": "uz-cc", "geo": "UZ", "product": "consumer_credit",
                 "price_change": "0.0", "inflation": "0.12", "policy_rate": "0.1"}]
        out = pipe.run(self._market_binding(), rows)   # без auto_action
        self.assertEqual(len(out["objects"]), 1)
        self.assertEqual(out["forecasts"], [])


class TestAutobind(unittest.TestCase):
    """Авто-конфигурация: биндинг/схема/PII/тип выводятся из сэмпла (минимум клиента)."""

    def test_infers_market_binding_and_type(self):
        from iki.integrations.autobind import infer_binding
        rows = [{"id": "m1", "country": "UZ", "inflation": "0.12",
                 "key_rate": "0.10", "price_change": "0.0", "junk_col": "x"}]
        out = infer_binding(rows, "acme", "webhook", "прогноз рынка")
        b = out["binding"]
        props = {m.target_prop for m in b.field_map}
        self.assertIn("inflation", props)
        self.assertIn("policy_rate", props)      # key_rate → policy_rate
        self.assertIn("pk", props)               # id → pk
        self.assertEqual(b.target_object_type, "CreditMarket")  # >=2 рут → рынок
        self.assertIn("junk_col", out["dropped"])               # неопознанное отброшено

    def test_detects_pii_and_minimizes(self):
        from iki.integrations.autobind import infer_binding
        rows = [{"customer_id": "c1", "email": "a@x.io", "phone": "+998...",
                 "balance": "1500", "random_note": "hi"}]
        out = infer_binding(rows, "acme", "webhook", "скоринг")
        pii = {m.target_prop for m in out["binding"].field_map if m.is_pii}
        self.assertTrue({"email", "phone"} <= pii)               # PII авто-помечен
        self.assertIn("random_note", out["dropped"])             # приватность по умолчанию
        self.assertEqual(out["binding"].target_object_type, "Customer")

    def test_value_based_email_detection(self):
        from iki.integrations.autobind import infer_field
        inf = infer_field("contact_col", ["john@acme.io", "jane@acme.io"])
        self.assertEqual(inf["target_prop"], "email")
        self.assertTrue(inf["is_pii"])

    def test_induce_object_type(self):
        from iki.integrations.autobind import infer_binding, induce_object_type
        rows = [{"id": "m1", "inflation": "0.1", "key_rate": "0.1"}]
        out = infer_binding(rows, "acme", "webhook", "p")
        ot = induce_object_type(out["object_type"], out["object_type_fields"])
        names = {p.name for p in ot.properties}
        self.assertIn("pk", names)
        self.assertIn("inflation", names)

    def test_zero_touch_to_forecast(self):
        """Клиент даёт только строки+цель → авто-биндинг → приём → прогноз."""
        from iki.integrations.autobind import infer_binding, induce_object_type
        from iki.integrations.runtime import IntegrationHub
        from iki.integrations.store import IntegrationStore
        from iki.integrations.pipeline import IngestPipeline
        from iki.ontology.kinetic import Ontology
        from iki.ontology.store import OntologyStore
        from iki.ontology.seed import action_types
        from dataclasses import replace
        rows = [{"id": "uz", "country": "UZ", "inflation": "0.12",
                 "key_rate": "0.10", "price_change": "0.0"}]
        out = infer_binding(rows, "acme", "webhook", "прогноз")
        # клиент подтверждает согласие одним действием
        binding = out["binding"]
        binding.consent = replace(binding.consent, granted=True)
        onto = Ontology(store=OntologyStore(_tmp()), simulator=_StubSim())
        onto.register_object_type(induce_object_type("CreditMarket",
                                                     out["object_type_fields"]))
        for at in action_types():
            if at.target_type == "CreditMarket":
                onto.register_action_type(at)
        hub = IntegrationHub(store=IntegrationStore(_tmp()), clock=lambda: 1.0)
        res = IngestPipeline(hub, onto, simulator=_StubSim()).run(
            binding, rows, auto_action="UpdateForecast")
        self.assertEqual(res["ingest"]["accepted"], 1)
        self.assertEqual(len(res["forecasts"]), 1)
        self.assertIsNotNone(res["forecasts"][0]["forecast_yes_rate"])


class TestDirectoryAndFlag(unittest.TestCase):
    def test_directory_has_categories(self):
        from iki.integrations import directory
        keys = {p.key for p in directory.all_platforms()}
        self.assertTrue({"salesforce", "postgres", "notion", "ga4"} <= keys)

    def test_rest_connector_parses_json(self):
        from iki.integrations.base import RestConnector
        from iki.integrations.schema import IntegrationBinding, ConsentScope
        b = IntegrationBinding("acme", "salesforce", "ref",
                               ConsentScope("acme", "p", granted=True),
                               endpoint="https://api/x")
        rows = RestConnector().pull(b, lambda url: '{"records":[{"a":1},{"a":2}]}')
        self.assertEqual(len(rows), 2)

    def test_flag_default_off(self):
        from iki import config
        os.environ.pop("IKI_INTEGRATIONS", None)
        self.assertFalse(config.integrations_default())


if __name__ == "__main__":
    unittest.main()
