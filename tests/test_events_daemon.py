# -*- coding: utf-8 -*-
"""Первый по-настоящему автономный контур платформы: фоновый демон сбора
новостей. run_once() -- чистая функция (clock/fetch_fn инъецируются),
start()/stop() -- тонкая обёртка потоком, проверяется отдельно и коротко."""

from __future__ import annotations

import time

from iki.events import EventStore
from iki.events_daemon import EventsDaemon
from iki.worldnews import NewsSource

_RSS = """<rss><channel><item><title>ЦБ поднял ключевую ставку</title>
<link>https://cbu.uz/1</link><description>до 15%</description></item></channel></rss>"""


def _fixed_clock(box):
    return lambda: box[0]


def test_run_once_collects_due_sources_and_stores_events(tmp_path):
    store = EventStore(root=tmp_path)
    box = [1000.0]
    d = EventsDaemon([NewsSource("a", "A", "http://a", category="international")],
                     fetch_fn=lambda url: _RSS, store=store, clock=_fixed_clock(box))
    new = d.run_once()
    assert len(new) == 1
    assert new[0].root_key == "central_bank.policy_rate"
    assert len(store.recent()) == 1


def test_run_once_skips_source_not_yet_due(tmp_path):
    store = EventStore(root=tmp_path)
    box = [1000.0]
    calls = []
    def fetch(url):
        calls.append(url)
        return _RSS
    d = EventsDaemon([NewsSource("a", "A", "http://a", category="international")],
                     fetch_fn=fetch, store=store, clock=_fixed_clock(box),
                     intervals={"international": 3600.0, "_default": 3600.0})
    d.run_once()
    assert len(calls) == 1
    box[0] += 10.0   # 10 сек спустя -- интервал (1ч) ещё не истёк
    d.run_once()
    assert len(calls) == 1   # источник не переспрашивался


def test_run_once_refetches_after_interval_elapses(tmp_path):
    store = EventStore(root=tmp_path)
    box = [1000.0]
    calls = []
    def fetch(url):
        calls.append(url)
        return _RSS
    d = EventsDaemon([NewsSource("a", "A", "http://a", category="international")],
                     fetch_fn=fetch, store=store, clock=_fixed_clock(box),
                     intervals={"international": 100.0, "_default": 100.0})
    d.run_once()
    box[0] += 200.0
    d.run_once()
    assert len(calls) == 2


def test_run_once_calls_on_new_event_callback(tmp_path):
    store = EventStore(root=tmp_path)
    seen = []
    d = EventsDaemon([NewsSource("a", "A", "http://a")], fetch_fn=lambda url: _RSS,
                     store=store, on_new_event=lambda ev: seen.append(ev.headline))
    d.run_once()
    assert seen == ["ЦБ поднял ключевую ставку"]


def test_second_run_same_content_does_not_refire_callback(tmp_path):
    """Дедуп по event_id -- один и тот же материал не поднимает событие дважды,
    даже если интервал истёк и лента спрошена заново."""
    store = EventStore(root=tmp_path)
    box = [1000.0]
    seen = []
    d = EventsDaemon([NewsSource("a", "A", "http://a")], fetch_fn=lambda url: _RSS,
                     store=store, clock=_fixed_clock(box),
                     intervals={"_default": 10.0}, on_new_event=lambda ev: seen.append(ev))
    d.run_once()
    box[0] += 20.0
    d.run_once()
    assert len(seen) == 1


def test_one_source_failing_does_not_stop_others(tmp_path):
    store = EventStore(root=tmp_path)
    def fetch(url):
        if url == "http://bad":
            raise TimeoutError()
        return _RSS
    d = EventsDaemon([NewsSource("bad", "Bad", "http://bad"),
                      NewsSource("ok", "Ok", "http://ok")], fetch_fn=fetch, store=store)
    new = d.run_once()
    assert len(new) == 1
    assert new[0].source_key == "ok"


def test_start_stop_thread_runs_and_terminates_cleanly(tmp_path):
    store = EventStore(root=tmp_path)
    d = EventsDaemon([NewsSource("a", "A", "http://a")], fetch_fn=lambda url: _RSS,
                     store=store, intervals={"_default": 0.01})
    d.start(wake_interval=0.05)
    time.sleep(0.3)
    d.stop(timeout=2.0)
    assert len(store.recent()) >= 1   # реально собрало хоть раз за время жизни потока
    assert d._thread is None          # поток завершился, не завис
