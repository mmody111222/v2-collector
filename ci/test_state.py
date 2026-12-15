#!/usr/bin/env python3
"""Unit tests for the persistent scheduler. Run: python -m pytest ci/test_state.py"""
from __future__ import annotations

import time

import state


def item(i: int, cc: str) -> dict:
    return {
        "key": f"vless://{i}@h{i}:443",
        "uri": f"vless://{i}@h{i}:443#{cc}",
        "endpoint": f"vless|h{i}|443|{i}",
        "scheme": "vless",
        "host": f"h{i}",
        "port": 443,
        "cred_hash": str(i),
        "claimed_cc": cc,
        "source": "test",
    }


def test_waterfill_covers_every_country_first():
    conn = state.connect(":memory:")
    items = [item(c * 100 + i, cc) for c, cc in enumerate(["US", "DE", "AE", "SA", "OM"])
             for i in range(20)]
    state.upsert_many(conn, items, now=1000)
    got = state.pick(conn, budget=25, now=1000, quota=3)
    assert len(got) == 25
    per = {}
    for r in got:
        per[r["claimed_cc"]] = per.get(r["claimed_cc"], 0) + 1
    assert set(per) == {"US", "DE", "AE", "SA", "OM"}
    assert min(per.values()) >= 3


def test_gap_quota_favours_zero_verified_countries():
    conn = state.connect(":memory:")
    # One huge country and one tiny country. The tiny one must still get past 3.
    state.upsert_many(conn, [item(i, "US") for i in range(100)], now=1000)
    state.upsert_many(conn, [item(1000 + i, "AE") for i in range(20)], now=1000)
    got = state.pick(conn, budget=20, now=1000, quota=3, gap_quota=10)
    per = {}
    for r in got:
        per[r["claimed_cc"]] = per.get(r["claimed_cc"], 0) + 1
    assert per["AE"] == 10
    assert per["US"] == 10


def test_pick_prefers_untested():
    conn = state.connect(":memory:")
    state.upsert_many(conn, [item(1, "US"), item(2, "US")], now=1000)
    state.record(conn, item(1, "US")["key"], ok=False, now=1000)
    got = state.pick(conn, budget=2, now=1000, quota=1)
    assert got[0]["key"] == item(2, "US")["key"]


def test_failure_backoff_and_dead_tier():
    conn = state.connect(":memory:")
    it = item(1, "US")
    state.upsert_many(conn, [it], now=1000)
    for n in range(3):
        state.record(conn, it["key"], ok=False, now=1000 + n, error="tcp")
    row = conn.execute("SELECT * FROM nodes WHERE key=?", (it["key"],)).fetchone()
    assert row["tier"] == "dead"
    assert row["fails"] == 3
    assert row["last_error"] == "tcp"
    assert row["next_test"] > 1002


def test_success_resets_consecutive_fails():
    conn = state.connect(":memory:")
    it = item(1, "US")
    state.upsert_many(conn, [it], now=1000)
    state.record(conn, it["key"], ok=False, now=1000)
    state.record(conn, it["key"], ok=False, now=1001)
    state.record(conn, it["key"], ok=True, now=1002)
    row = conn.execute("SELECT * FROM nodes WHERE key=?", (it["key"],)).fetchone()
    assert row["fails"] == 0
    assert row["tier"] == "verified"


def test_three_passes_make_stable():
    conn = state.connect(":memory:")
    it = item(1, "US")
    state.upsert_many(conn, [it], now=1000)
    for n in range(3):
        state.record(conn, it["key"], ok=True, now=1000 + n * 3600,
                     latency_ms=50 + n)
    row = conn.execute("SELECT * FROM nodes WHERE key=?", (it["key"],)).fetchone()
    assert row["tier"] == "stable"
    assert row["passes"] == 3
    assert row["last_ok"] == 1000 + 2 * 3600


def test_upsert_keeps_first_seen_and_claim():
    conn = state.connect(":memory:")
    it = item(1, "AE")
    state.upsert_many(conn, [it], now=1000)
    it2 = dict(it, claimed_cc=None, source="other")
    state.upsert_many(conn, [it2], now=2000)
    row = conn.execute("SELECT * FROM nodes WHERE key=?", (it["key"],)).fetchone()
    assert row["first_seen"] == 1000
    assert row["last_seen"] == 2000
    assert row["claimed_cc"] == "AE"


def test_explore_reserves_share_for_unclaimed():
    conn = state.connect(":memory:")
    ccs = ["C%02d" % i for i in range(20)]
    items = [item(c * 1000 + i, cc) for c, cc in enumerate(ccs) for i in range(10)]
    items += [item(50000 + i, None) for i in range(100)]
    state.upsert_many(conn, items, now=1000)
    got = state.pick(conn, budget=100, now=1000, quota=2, gap_quota=4, explore=0.2)
    xx = [r for r in got if not r["claimed_cc"]]
    assert len(xx) == 20  # 20% of the budget, not zero and not the whole budget
    assert any(r["claimed_cc"] == "C00" for r in got)
    keys = [r["key"] for r in got]
    assert len(keys) == len(set(keys))


def test_country_stats_counts_tiers():
    conn = state.connect(":memory:")
    state.upsert_many(conn, [item(1, "AE"), item(2, "AE"), item(3, "SA")], now=1000)
    state.record(conn, item(1, "AE")["key"], ok=True, now=1000)
    stats = {r["cc"]: r for r in state.country_stats(conn)}
    assert stats["AE"]["supply"] == 2
    assert stats["AE"]["tested"] == 1
    assert stats["AE"]["verified"] == 1
    assert stats["SA"]["verified"] == 0
