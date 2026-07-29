# -*- coding: utf-8 -*-
"""Третий автономный контур платформы (Фаза D): CompetitorsDaemon. run_once()
-- чистая функция (fetch_fn/events_provider/clock инъецируются), start()/stop()
-- тонкая обёртка потоком -- тот же контракт, что EventsDaemon/IntegrationsDaemon."""

from __future__ import annotations

import time

from iki.competitors import CompetitorStore, MentionStore, SnapshotStore
from iki.competitors_daemon import CompetitorsDaemon
from iki.events import WorldEvent


def _fixed_clock(box):
    return lambda: box[0]


def _event(event_id, headline, ts=1000.0):
    return WorldEvent(event_id=event_id, ts=ts, headline=headline, source_key="test")


def _daemon(tmp_path, fetch_fn=None, events=None, **kw):
    cs = CompetitorStore(root=tmp_path)
    ss = SnapshotStore(root=tmp_path)
    ms = MentionStore(root=tmp_path)
    d = CompetitorsDaemon(competitor_store=cs, snapshot_store=ss, mention_store=ms,
                          fetch_fn=fetch_fn, events_provider=(lambda: events or []), **kw)
    return d, cs, ss, ms


def test_run_once_finds_mention_and_dedups_on_replay(tmp_path):
    d, cs, ss, ms = _daemon(tmp_path, events=[_event("e1", "Ромашка снизила цены")])
    c = cs.create("Ромашка")
    results = d.run_once()
    assert len(results) == 1 and results[0]["type"] == "mention"
    # тот же проход снова -- то же событие не должно поднять наводку повторно
    results2 = d.run_once()
    assert results2 == []


def test_run_once_snapshots_due_competitor(tmp_path):
    box = [1000.0]
    d, cs, ss, ms = _daemon(tmp_path, fetch_fn=lambda url: "цена 100",
                            clock=_fixed_clock(box))
    c = cs.create("Ромашка", public_url="https://romashka.example")
    first = d.run_once()
    assert first == []                          # первый снимок -- не с чем сравнивать
    assert ss.last(c.competitor_id) is not None


def test_run_once_detects_page_change_after_interval(tmp_path):
    box = [1000.0]
    calls = []
    def fetch(url):
        calls.append(url)
        return "цена 100" if len(calls) == 1 else "цена 50 распродажа сегодня"
    d, cs, ss, ms = _daemon(tmp_path, fetch_fn=fetch, clock=_fixed_clock(box),
                            snapshot_interval=100.0)
    c = cs.create("Ромашка", public_url="https://romashka.example")
    d.run_once()
    box[0] += 200.0
    results = d.run_once()
    assert len(results) == 1 and results[0]["type"] == "page_change"
    assert results[0]["competitor_name"] == "Ромашка"


def test_snapshot_not_yet_due_is_skipped(tmp_path):
    box = [1000.0]
    calls = []
    d, cs, ss, ms = _daemon(tmp_path, fetch_fn=lambda url: (calls.append(url), "x")[1],
                            clock=_fixed_clock(box), snapshot_interval=1000.0)
    cs.create("Ромашка", public_url="https://romashka.example")
    d.run_once()
    box[0] += 10.0
    d.run_once()
    assert len(calls) == 1        # интервал не истёк -- второй снимок не снимался


def test_competitor_without_public_url_is_never_snapshotted(tmp_path):
    calls = []
    d, cs, ss, ms = _daemon(tmp_path, fetch_fn=lambda url: (calls.append(url), "x")[1])
    cs.create("Ромашка", public_url="")
    d.run_once()
    assert calls == []


def test_one_competitor_site_failing_does_not_stop_others(tmp_path):
    def fetch(url):
        if "bad" in url:
            raise TimeoutError()
        return "текст страницы"
    d, cs, ss, ms = _daemon(tmp_path, fetch_fn=fetch)
    bad = cs.create("Плохой", public_url="https://bad.example")
    good = cs.create("Хороший", public_url="https://good.example")
    # первый снимок ни у кого не "изменение", но и не должен упасть на плохом
    results = d.run_once()
    assert results == []
    assert ss.last(bad.competitor_id) is None      # сбойный -- снимка нет, демон не упал
    assert ss.last(good.competitor_id) is not None  # хороший всё же снялся


def test_start_stop_thread_runs_and_terminates_cleanly(tmp_path):
    d, cs, ss, ms = _daemon(tmp_path, fetch_fn=lambda url: "x",
                            events=[_event("e1", "Ромашка в новостях")],
                            snapshot_interval=0.01)
    c = cs.create("Ромашка", public_url="https://romashka.example")
    d.start(wake_interval=0.05)
    time.sleep(0.3)
    d.stop(timeout=2.0)
    assert d._thread is None
    assert ms.already_seen(c.competitor_id, "e1") is True   # реально нашло упоминание за время жизни потока
    assert ss.last(c.competitor_id) is not None              # и реально сняло снимок
