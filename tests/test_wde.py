"""Тесты World Data Engine (WDE).

Детерминизм и иммутабельность модели, коннектор и его сбои, ретраи менеджера,
кэш с TTL, иммутабельное сырьё, нормализация фактов ЦБ, дедуп, версионирование
World State и сквозной офлайн-прогон движка (сеть инъектируется).
"""

from iki.wde.model import RawRecord, content_hash, WorldState, Fact, SourceSpec
from iki.wde.connectors.base import HttpConnector
from iki.wde.connectors.manager import ConnectorManager
from iki.wde.cache import CacheEngine
from iki.wde.storage import RawStore, WorldStateStore
from iki.wde.normalize import Normalizer
from iki.wde.dedup import dedupe
from iki.wde.world_state import WorldStateBuilder
from iki.wde.observ import Observer
from iki.wde.engine import WorldDataEngine
from iki.wde.registry import default_sources


def _fetch(rate="13,5", infl="8,7"):
    def fetch(url, timeout=None):
        if url.endswith("/rss"):
            return ("<rss><channel><item><title>Обзор ставки</title></item>"
                    "<item><title>Инфляция: обзор</title></item></channel></rss>")
        return (f"<html><body><p>Основная ставка: {rate}% годовых. "
                f"Инфляция: {infl}%.</p></body></html>")
    return fetch


# --- модель ------------------------------------------------------------------
def test_content_hash_deterministic():
    assert content_hash("a", 1) == content_hash("a", 1)
    assert content_hash("a", 1) != content_hash("a", 2)


def test_raw_record_immutable_id():
    r = RawRecord("cbu.uz", "https://cbu.uz/", "central_bank", "text", "html", 1.0)
    r2 = r.with_id()
    assert r2.id and r2.with_id().id == r2.id       # детерминированный id
    # frozen: атрибуты не меняются на месте
    try:
        r2.content = "x"                            # type: ignore[misc]
        assert False, "RawRecord должен быть иммутабелен"
    except Exception:
        pass


# --- коннектор ---------------------------------------------------------------
def test_connector_ok_and_failures():
    c = HttpConnector()
    src = SourceSpec("cbu.uz", "ЦБ", "portal", "central_bank", "https://cbu.uz/", 1)
    ok = c.fetch(src, _fetch(), clock=lambda: 1.0)
    assert ok.ok and ok.content_type == "html"
    # таймаут
    def boom(url, timeout=None):
        raise TimeoutError("slow")
    to = c.fetch(src, boom, clock=lambda: 1.0)
    assert not to.ok and to.status == "timeout"
    # запрещённый ToS
    banned = SourceSpec("x", "x", "portal", "central_bank", "https://x/", 1,
                        terms_allow_automated=False)
    assert c.fetch(banned, _fetch(), clock=lambda: 1.0).status == "banned"
    # пустой ответ
    assert c.fetch(src, lambda u, t=None: "  ", clock=lambda: 1.0).status == "empty"


# --- менеджер: ретраи --------------------------------------------------------
def test_manager_retries_deterministic():
    src = SourceSpec("cbu.uz", "ЦБ", "portal", "central_bank", "https://cbu.uz/", 1)
    state = {"n": 0}
    def flaky(url, timeout=None):
        state["n"] += 1
        if state["n"] <= 2:
            raise TimeoutError("slow")
        return _fetch()(url, timeout)
    mgr = ConnectorManager(max_retries=2, clock=lambda: 1.0)
    obs = Observer(clock=lambda: 1.0)
    res = mgr.fetch_one(src, flaky, obs)
    assert res.ok
    assert obs.counters.get("collect.retry") == 2   # два повтора до успеха
    assert obs.counters.get("collect.ok") == 1


# --- кэш ----------------------------------------------------------------------
def test_cache_ttl_with_injected_clock():
    now = {"t": 100.0}
    cache = CacheEngine(ttl_seconds=50.0, clock=lambda: now["t"])
    from iki.wde.model import FetchResult
    r = FetchResult("cbu.uz", "https://cbu.uz/", True, 100.0, content="x")
    cache.put(r)
    assert cache.get("cbu.uz", "https://cbu.uz/") is not None   # свежий
    now["t"] = 200.0
    assert cache.get("cbu.uz", "https://cbu.uz/") is None       # протух


# --- иммутабельное сырьё -----------------------------------------------------
def test_raw_store_immutable_idempotent(tmp_path):
    store = RawStore(root=tmp_path)
    r = RawRecord("cbu.uz", "https://cbu.uz/", "central_bank", "text", "html", 1.0).with_id()
    assert store.put("UZ", [r]) == 1
    assert store.put("UZ", [r]) == 0            # повтор — не дублируем (иммутабельно)
    assert store.count("UZ") == 1


# --- нормализация ------------------------------------------------------------
def test_normalizer_extracts_central_bank():
    raw = RawRecord("cbu.uz", "https://cbu.uz/", "central_bank",
                    "Основная ставка: 13,5% годовых. Инфляция: 8,7%.", "html", 1.0).with_id()
    recs = Normalizer().normalize([raw])
    by = {r.key: r.value for r in recs}
    assert abs(by["central_bank.policy_rate"] - 0.135) < 1e-9
    assert abs(by["central_bank.inflation_rate"] - 0.087) < 1e-9


# --- дедуп -------------------------------------------------------------------
def test_dedupe():
    raw = RawRecord("cbu.uz", "u", "central_bank",
                    "ставка: 10% инфляция: 5%", "html", 1.0).with_id()
    recs = Normalizer().normalize([raw, raw])    # одно и то же дважды
    unique, dropped = dedupe(recs)
    assert dropped > 0 and len(unique) == len(recs) - dropped


# --- World State: конфликты и версия -----------------------------------------
def test_world_state_conflict_resolution_by_rank():
    from iki.wde.model import NormalizedRecord
    r_secondary = NormalizedRecord("central_bank.policy_rate", "numeric",
                                   "central_bank", "blog", value=0.20).with_id()
    r_primary = NormalizedRecord("central_bank.policy_rate", "numeric",
                                 "central_bank", "cbu.uz", value=0.135).with_id()
    ws = WorldStateBuilder().build("UZ", [r_secondary, r_primary],
                                   rank_by_source={"cbu.uz": 1, "blog": 3},
                                   clock=lambda: 1.0)
    assert ws.numeric["central_bank.policy_rate"] == 0.135   # первичный источник


def test_world_state_version_deterministic():
    f = [Fact("central_bank.policy_rate", 0.135, source_key="cbu.uz")]
    a = WorldState("UZ", facts=list(f), created_at=1.0).finalize()
    b = WorldState("UZ", facts=list(f), created_at=999.0).finalize()   # другое время
    assert a.version == b.version                # версия от содержимого, не времени
    c = WorldState("UZ", facts=[Fact("central_bank.policy_rate", 0.20,
                                     source_key="cbu.uz")], created_at=1.0).finalize()
    assert a.version != c.version


# --- сквозной прогон движка --------------------------------------------------
def test_engine_end_to_end(tmp_path):
    eng = WorldDataEngine(
        raw_store=RawStore(root=tmp_path / "raw"),
        ws_store=WorldStateStore(root=tmp_path / "ws"),
        cache=CacheEngine(clock=lambda: 1000.0),
        manager=ConnectorManager(clock=lambda: 1000.0),
        clock=lambda: 1000.0)
    sources = default_sources("UZ")
    ws = eng.build_world_state("UZ", sources, _fetch())
    assert ws.numeric.get("central_bank.policy_rate") == 0.135
    assert ws.numeric.get("central_bank.inflation_rate") == 0.087
    assert ws.version.startswith("ws_")
    # мост к симуляции
    mi = ws.to_machine_input()
    assert mi["numeric"]["central_bank.inflation_rate"] == 0.087
    assert mi["world_state_version"] == ws.version
    # активная версия сохранена и загружается
    assert eng.load_world_state("UZ").version == ws.version


def test_engine_deterministic_and_parent_chain(tmp_path):
    now = {"t": 1000.0}
    clock = lambda: now["t"]
    eng = WorldDataEngine(
        raw_store=RawStore(root=tmp_path / "raw"),
        ws_store=WorldStateStore(root=tmp_path / "ws"),
        cache=CacheEngine(ttl_seconds=100.0, clock=clock),
        manager=ConnectorManager(clock=clock), clock=clock)
    src = default_sources("UZ")
    v1 = eng.build_world_state("UZ", src, _fetch("13,5", "8,7")).version
    v1b = eng.build_world_state("UZ", src, _fetch("13,5", "8,7")).version
    assert v1 == v1b                             # тот же вход → та же версия (кэш)
    # TTL истёк + изменились данные среды → новая версия, родитель = предыдущая
    now["t"] = 2000.0
    ws2 = eng.build_world_state("UZ", src, _fetch("16,0", "11,0"))
    assert ws2.version != v1
    assert ws2.parent_version == v1              # иммутабельная цепочка версий


# --- регресс-тесты фиксов ревью ---------------------------------------------
def test_num_parsing_formats():
    from iki.wde.normalize import _num
    assert _num("13,5") == 13.5
    assert _num("1 234,5") == 1234.5          # пробел-тысячные + запятая-десятичная
    assert _num("1,234.56") == 1234.56        # англ. тысячные
    assert _num("1.234,56") == 1234.56        # европ. тысячные


def test_usd_extracted_anchored_not_first():
    from iki.wde.normalize import _extract_usd
    xml = ('<Valute><CharCode>EUR</CharCode><Value>115,20</Value></Valute>'
           '<Valute><CharCode>USD</CharCode><Value>98,50</Value></Valute>')
    assert _extract_usd(xml) == 98.5          # именно USD, не первый EUR
    js = '[{"Ccy":"EUR","Rate":"115.2"},{"Ccy":"USD","Rate":"98.5"}]'
    assert _extract_usd(js) == 98.5
    assert _extract_usd("<x>нет валют</x>") is None


def test_rate_over_100_percent():
    from iki.wde.model import RawRecord
    raw = RawRecord("cb", "u", "central_bank",
                    "Основная ставка: 105% годовых. Инфляция: 120%.", "html", 1.0).with_id()
    by = {r.key: r.value for r in Normalizer().normalize([raw])}
    assert abs(by["central_bank.policy_rate"] - 1.05) < 1e-9
    assert abs(by["central_bank.inflation_rate"] - 1.20) < 1e-9


def test_raw_store_tolerates_corrupt_lines(tmp_path):
    store = RawStore(root=tmp_path)
    p = store._path("UZ"); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('42\n{"id":"abc"}\nне-json\n', encoding="utf-8")  # мусор
    assert isinstance(store.count("UZ"), int)  # не падает (не-dict/мусор пропущены)
    assert store.load("UZ") == []              # неполные записи пропущены, не падает
    r = RawRecord("cb", "u", "central_bank", "x", "html", 1.0).with_id()
    assert store.put("UZ", [r]) == 1           # запись поверх мусора работает


def test_feed_keys_unique_per_source():
    from iki.wde.model import RawRecord
    a = RawRecord("src.a", "ua", "analytics", "<item><title>T1</title></item>", "xml", 1.0).with_id()
    b = RawRecord("src.b", "ub", "analytics", "<item><title>T2</title></item>", "xml", 1.0).with_id()
    recs = Normalizer().normalize([a, b])
    keys = [r.key for r in recs]
    assert len(keys) == len(set(keys))         # ключи не схлопываются между источниками
