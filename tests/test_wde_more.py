"""Тесты дополнительных модулей WDE: Scheduler, Entity Resolver, Knowledge
Graph, Fact Extraction (детерминированность, каденция, валидация)."""

from iki.wde.model import SourceSpec, WorldState, Fact, RawRecord
from iki.wde.scheduler import Scheduler
from iki.wde.entities import EntityResolver, canonical_name
from iki.wde.knowledge_graph import KnowledgeGraph
from iki.wde.facts import FactExtractor


# --- Scheduler ---------------------------------------------------------------
def test_scheduler_cadence():
    now = {"t": 1000.0}
    sch = Scheduler(intervals={"cbu.uz": 100.0}, clock=lambda: now["t"])
    src = [SourceSpec("cbu.uz", "ЦБ", "portal", "central_bank", "u", 1)]
    assert sch.due(src) == src               # ни разу не собирали → пора
    sch.mark_collected("cbu.uz")
    assert sch.due(src) == []                # только что собрали → рано
    now["t"] = 1101.0                        # прошёл интервал
    assert sch.due(src) == src               # снова пора


# --- Entity Resolver ---------------------------------------------------------
def test_entity_resolver_merges_variants():
    r = EntityResolver()
    ents = r.resolve([
        ("Центральный банк Узбекистана", "org", {"geo": "UZ"}),
        ("центральный банк узбекистана", "org", {}),   # тот же, иное написание
        ("Нацбанк Казахстана", "org", {}),
    ])
    assert len(ents) == 2                    # два уникальных
    cb = [e for e in ents if "Узбекистан" in e.name][0]
    assert cb.aliases                        # вариант написания стал алиасом
    # детерминизм id
    assert r.resolve([("Нацбанк Казахстана", "org", {})])[0].id == \
           [e for e in ents if "Казахстан" in e.name][0].id


def test_canonical_name():
    assert canonical_name("«ЦБ»  РУз.") == "цб руз"


# --- Knowledge Graph ---------------------------------------------------------
def test_knowledge_graph_build_and_query():
    ws = WorldState("UZ", facts=[
        Fact("central_bank.policy_rate", 0.135, category="central_bank", source_key="cbu.uz"),
        Fact("central_bank.inflation_rate", 0.087, category="central_bank", source_key="cbu.uz"),
    ]).finalize()
    kg = KnowledgeGraph().build(ws)
    assert kg.to_dict()["n_nodes"] >= 3      # 2 факта + источник + категория
    facts = kg.facts_by_category("central_bank")
    assert len(facts) == 2
    # детерминизм
    kg2 = KnowledgeGraph().build(ws)
    assert kg.to_dict() == kg2.to_dict()


# --- Fact Extraction ---------------------------------------------------------
def test_fact_extractor_rejects_implausible():
    good = RawRecord("cbu.uz", "u", "central_bank",
                     "ставка: 13,5% инфляция: 8,7%", "html", 1.0).with_id()
    bad = RawRecord("blog", "u", "central_bank",
                    "ставка: 500% инфляция: 9%", "html", 1.0).with_id()  # 500%→5.0 вне [0;2]
    kept, rejected = FactExtractor().extract([good, bad])
    keys = {r.key for r in kept if r.kind == "numeric"}
    assert "central_bank.policy_rate" in keys
    assert any(x["reason"].startswith("вне диапазона") for x in rejected)
