"""Тесты слоя масштабирования: очистка грязных данных, партиционированное озеро,
ОГРАНИЧЕННАЯ память при любом объёме, дедуп по шардам, лайндж, детерминизм."""

import os
import tempfile
import unittest
from pathlib import Path


def setUpModule():
    os.environ["IKI_DATA_DIR"] = tempfile.mkdtemp()


def _tmp() -> Path:
    return Path(tempfile.mkdtemp())


def _dirty_stream(n, dup_every=7):
    """Грязный поток: пропуски, кривые типы, мусор, дубликаты."""
    def gen():
        for i in range(n):
            rec = {"id": str(i), "amount": str(1000 + i % 500),
                   "region": ["JP-14", "JP-02", "n/a", ""][i % 4],
                   "email": f"u{i%50}@x.io", "flag": ["true", "false", "?"][i % 3]}
            if i % 5 == 0:
                rec["amount"] = "garbage"            # кривой тип
            if i % dup_every == 0 and i > 0:
                yield {"id": str(i - 1), "amount": str(1000 + (i - 1) % 500),
                       "region": ["JP-14", "JP-02", "n/a", ""][(i - 1) % 4],
                       "email": f"u{(i-1)%50}@x.io",
                       "flag": ["true", "false", "?"][(i - 1) % 3]}   # дубль
            yield rec
    return gen


class TestClean(unittest.TestCase):
    def test_infer_and_coerce(self):
        from iki.scale.clean import infer_schema, Cleaner
        schema = infer_schema([{"a": "1", "b": "hello", "c": "true"}])
        self.assertEqual(schema["a"], "number")
        self.assertEqual(schema["c"], "bool")
        c = Cleaner(schema)
        out, q, issues = c.clean({"a": "5", "b": "hi", "c": "false"})
        self.assertEqual(out["a"], 5.0)
        self.assertFalse(out["c"])
        self.assertEqual(q, 1.0)

    def test_garbage_and_quality(self):
        from iki.scale.clean import Cleaner
        c = Cleaner({"a": "number", "b": "string"})
        out, q, issues = c.clean({"a": "n/a", "b": "ok"})
        self.assertNotIn("a", out)               # мусор отброшен
        self.assertEqual(q, 0.5)                  # 1 из 2 валидно
        self.assertTrue(issues)

    def test_pii_tagged(self):
        from iki.scale.clean import Cleaner
        c = Cleaner({"email": "string", "amount": "number"})
        out, _q, _i = c.clean({"email": "a@x.io", "amount": "5"})
        self.assertIn("email", out["_pii"])


class TestStoreAndPartition(unittest.TestCase):
    def test_roundtrip(self):
        from iki.scale.local import LocalObjectStore
        s = LocalObjectStore(_tmp())
        s.write("ds", "shard0001", [{"x": 1}, {"x": 2}])
        self.assertEqual(list(s.read("ds", "shard0001")), [{"x": 1}, {"x": 2}])
        self.assertEqual(s.partitions("ds"), ["shard0001"])

    def test_partitioner_stable(self):
        from iki.scale.local import HashPartitioner
        p1 = HashPartitioner("id", 16); p2 = HashPartitioner("id", 16)
        r = {"id": "abc123"}
        self.assertEqual(p1.partition_of(r), p2.partition_of(r))   # детерминизм


class TestChannelBoundedMemory(unittest.TestCase):
    def test_bounded_memory_and_ingest(self):
        from iki.scale import (LocalObjectStore, HashPartitioner, IngestChannel,
                               Catalog, PartitionedProcessor, StreamSource)
        root = _tmp()
        store = LocalObjectStore(root); cat = Catalog(root)
        ch = IngestChannel(store, HashPartitioner("id", 8), catalog=cat)
        N = 20000
        rep = ch.ingest(StreamSource(_dirty_stream(N)), "raw", batch_size=500)
        # ПАМЯТЬ ОГРАНИЧЕНА: пиковый батч ≤ batch_size, независимо от N=20000
        self.assertLessEqual(rep["peak_batch"], 500)
        self.assertGreater(rep["written"], 0)
        # обработка партиционно: count == written
        proc = PartitionedProcessor(store)
        self.assertEqual(proc.count("raw"), rep["written"])
        # лайндж записан
        self.assertTrue(cat.lineage_of("raw"))

    def test_quality_filter(self):
        from iki.scale import (LocalObjectStore, HashPartitioner, IngestChannel,
                               StreamSource)
        store = LocalObjectStore(_tmp())
        ch = IngestChannel(store, HashPartitioner("id", 4))
        rep = ch.ingest(StreamSource(_dirty_stream(1000)), "raw",
                        batch_size=200, min_quality=1.0)   # только идеальные записи
        self.assertGreater(rep["dropped_quality"], 0)      # грязные отброшены

    def test_compact_dedup_across_shards(self):
        from iki.scale import (LocalObjectStore, HashPartitioner, IngestChannel,
                               StreamSource, PartitionedProcessor)
        store = LocalObjectStore(_tmp())
        ch = IngestChannel(store, HashPartitioner("id", 8))
        # много дублей (dup_every=2) — межбатчевые дубли остаются до компакции
        ch.ingest(StreamSource(_dirty_stream(4000, dup_every=2)), "raw", batch_size=100)
        proc = PartitionedProcessor(store)
        before = proc.count("raw")
        res = proc.compact_dedup("raw")               # полный дедуп по шардам
        after = proc.count("raw")
        self.assertLess(after, before)                # дубли убраны
        self.assertEqual(after, res["kept"])

    def test_deterministic(self):
        from iki.scale import LocalObjectStore, HashPartitioner, IngestChannel, StreamSource
        def run():
            store = LocalObjectStore(_tmp())
            ch = IngestChannel(store, HashPartitioner("id", 8))
            r = ch.ingest(StreamSource(_dirty_stream(2000)), "raw", batch_size=300)
            return r["written"], r["dropped_dupes"], r["partitions"]
        self.assertEqual(run(), run())


class TestFlag(unittest.TestCase):
    def test_flag_off(self):
        from iki import config
        os.environ.pop("IKI_SCALE", None)
        self.assertFalse(config.scale_default())


if __name__ == "__main__":
    unittest.main()
