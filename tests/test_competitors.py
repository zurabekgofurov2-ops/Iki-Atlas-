# -*- coding: utf-8 -*-
"""Конкурентная разведка на публичных данных (Фаза D) — реестр (мандат, как у
partners.py), упоминания в мировых событиях (наводка, не вердикт), структурные
снимки публичной страницы (хэш/объём, не полный текст, не утверждение о ПРИЧИНЕ
изменения)."""

from __future__ import annotations

import time

from iki.competitors import (
    Competitor, CompetitorStore, MentionStore, PageChangeSignal, PageSnapshot,
    SnapshotStore, find_mentions, recent_signals, snapshot_page,
)
from iki.events import WorldEvent


def _event(event_id, headline, summary="", ts=1000.0):
    return WorldEvent(event_id=event_id, ts=ts, headline=headline, summary=summary,
                      source_key="test")


# ------------------------------------------------------------ CompetitorStore
def test_create_and_list(tmp_path):
    store = CompetitorStore(root=tmp_path)
    c = store.create("Ромашка", public_url="https://romashka.example", notes="прямой конкурент")
    assert c.competitor_id
    assert store.all() == [c]
    assert store.get(c.competitor_id) == c


def test_delete_is_tombstoned_and_reload_safe(tmp_path):
    store = CompetitorStore(root=tmp_path)
    c = store.create("Ромашка")
    assert store.delete(c.competitor_id) is True
    assert store.all() == []
    # переоткрытие -- переигрывает журнал, включая tombstone
    store2 = CompetitorStore(root=tmp_path)
    assert store2.all() == []
    assert store.delete("нет-такого") is False


def test_reload_persists_across_instances(tmp_path):
    CompetitorStore(root=tmp_path).create("Ромашка", public_url="https://x.example")
    reloaded = CompetitorStore(root=tmp_path)
    assert len(reloaded.all()) == 1
    assert reloaded.all()[0].name == "Ромашка"


# --------------------------------------------------------------- find_mentions
def test_finds_mention_by_word_boundary():
    c = Competitor(competitor_id="c1", name="Ромашка")
    events = [_event("e1", "Ромашка объявила о снижении цен"),
             _event("e2", "Ничего не относящееся к делу")]
    found = find_mentions(c, events)
    assert [e.event_id for e in found] == ["e1"]


def test_does_not_match_substring_inside_another_word():
    """«Ромашка» не должна ловиться внутри «Ромашкаленд» -- граница слова,
    не substring (та же дисциплина, что iki.events.match_root)."""
    c = Competitor(competitor_id="c1", name="Ромашка")
    events = [_event("e1", "Открылся новый парк Ромашкаленд")]
    assert find_mentions(c, events) == []


def test_empty_name_never_matches():
    c = Competitor(competitor_id="c1", name="")
    events = [_event("e1", "Что угодно")]
    assert find_mentions(c, events) == []


# -------------------------------------------------------------------- MentionStore
def test_mention_store_dedup(tmp_path):
    ms = MentionStore(root=tmp_path)
    ev = _event("e1", "Ромашка в новостях")
    assert ms.already_seen("c1", "e1") is False
    ms.record("c1", ev)
    assert ms.already_seen("c1", "e1") is True
    assert len(ms.recent("c1")) == 1
    # переоткрытие -- дедуп сохраняется (не в памяти, а в журнале)
    ms2 = MentionStore(root=tmp_path)
    assert ms2.already_seen("c1", "e1") is True


# --------------------------------------------------------------- snapshot_page
def test_first_snapshot_is_not_a_change(tmp_path):
    store = SnapshotStore(root=tmp_path)
    c = Competitor(competitor_id="c1", name="Ромашка", public_url="https://romashka.example")
    change = snapshot_page(c, lambda url: "цена: 100", store, now=1000.0)
    assert change is None                      # не с чем сравнивать
    assert store.last("c1").word_count == 2


def test_second_snapshot_detects_change(tmp_path):
    store = SnapshotStore(root=tmp_path)
    c = Competitor(competitor_id="c1", name="Ромашка", public_url="https://romashka.example")
    snapshot_page(c, lambda url: "цена: 100", store, now=1000.0)
    change = snapshot_page(c, lambda url: "цена: 90 скидка сегодня", store, now=2000.0)
    assert isinstance(change, PageChangeSignal)
    assert change.previous_word_count == 2
    assert change.current_word_count == 4
    assert change.to_dict()["word_count_delta"] == 2


def test_identical_snapshot_is_not_a_change(tmp_path):
    store = SnapshotStore(root=tmp_path)
    c = Competitor(competitor_id="c1", name="Ромашка", public_url="https://romashka.example")
    snapshot_page(c, lambda url: "цена: 100", store, now=1000.0)
    change = snapshot_page(c, lambda url: "цена: 100", store, now=2000.0)
    assert change is None


def test_no_public_url_returns_none_not_error(tmp_path):
    store = SnapshotStore(root=tmp_path)
    c = Competitor(competitor_id="c1", name="Ромашка", public_url="")
    assert snapshot_page(c, lambda url: "текст", store) is None
    assert store.last("c1") is None


# --------------------------------------------------------------- recent_signals
def test_recent_signals_combines_mentions_and_page_changes(tmp_path):
    cs = CompetitorStore(root=tmp_path)
    ms = MentionStore(root=tmp_path)
    ss = SnapshotStore(root=tmp_path)
    c = cs.create("Ромашка", public_url="https://romashka.example")
    ms.record(c.competitor_id, _event("e1", "Ромашка в новостях", ts=500.0))
    ss.append(PageSnapshot(competitor_id=c.competitor_id, fetched_at=100.0,
                           content_hash="h1", word_count=10))
    ss.append(PageSnapshot(competitor_id=c.competitor_id, fetched_at=200.0,
                           content_hash="h2", word_count=50))
    sigs = recent_signals(cs, ms, ss)
    types = {s["type"] for s in sigs}
    assert types == {"mention", "page_change"}
    change = next(s for s in sigs if s["type"] == "page_change")
    assert change["previous_word_count"] == 10 and change["current_word_count"] == 50


def test_recent_signals_empty_when_no_competitors(tmp_path):
    cs = CompetitorStore(root=tmp_path)
    ms = MentionStore(root=tmp_path)
    ss = SnapshotStore(root=tmp_path)
    assert recent_signals(cs, ms, ss) == []
