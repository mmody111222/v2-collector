#!/usr/bin/env python3
"""Unit tests for parsing and feed wiring. No network, no Xray."""
from __future__ import annotations

import base64
import json
import os
import tempfile

import collect_real as cr
import state

UUID = "11111111-1111-1111-1111-111111111111"


def test_claim_country_and_blocklist():
    assert cr.claim_cc("[4707][US][0][SS]") == "US"
    assert cr.claim_cc("[14977][SC][0][SS]") == "SC"
    assert cr.claim_cc("SS node") is None
    assert cr.claim_cc("CF node") is None
    assert cr.source_cc("https://x/Countries/Egypt.txt") == "EG"
    assert cr.source_cc("https://x/Splitted-By-Country/AE.txt") == "AE"


def test_parse_vless_keeps_credential_and_remark():
    p = cr.parse(f"vless://{UUID}@example.com:443?type=ws&security=tls#AE%20node")
    assert p["kind"] == "vless"
    assert p["host"] == "example.com"
    assert p["port"] == 443
    assert p["cred"] == UUID
    assert p["remark"] == "AE node"


def test_parse_vmess():
    body = {"v": "2", "ps": "US node", "add": "1.2.3.4", "port": "443",
            "id": UUID, "net": "ws", "tls": "tls"}
    uri = "vmess://" + base64.b64encode(json.dumps(body).encode()).decode()
    p = cr.parse(uri)
    assert p["kind"] == "vmess"
    assert p["host"] == "1.2.3.4"
    assert p["port"] == 443
    assert p["cred"] == UUID
    assert p["remark"] == "US node"


def test_tcp_filter_marks_checked_and_stops_at_need():
    items = [{"key": "k%d" % i, "host": "h", "port": 1} for i in range(60)]

    async def fake(batch):
        for it in batch:
            it["tcp_checked"] = True
        return batch[:20]

    old = cr.tcp_batch
    cr.tcp_batch = fake
    try:
        got = cr.tcp_filter(items, chunk=20, need=5)
    finally:
        cr.tcp_batch = old
    assert len(got) == 20
    assert all(it.get("tcp_checked") for it in items[:20])
    assert not any(it.get("tcp_checked") for it in items[20:])


def test_expand_body_decodes_embedded_base64():
    uri = "vless://" + UUID + "@example.com:443?type=ws#AE"
    blob = base64.b64encode(uri.encode()).decode()
    page = "<html><body><p>mirror</p><code>%s</code></body></html>" % blob
    got = cr.expand_body(page)
    assert uri in got
    assert cr.expand_body("nothing here") == []
    # A whole-body base64 subscription still works.
    whole = "vless://%s@example.com:443#DE\nvless://%s@b.example:443#OM" % (UUID, UUID)
    assert len(cr.expand_body(base64.b64encode(whole.encode()).decode())) == 2


def test_expand_body_decodes_large_wrapped_base64():
    # Three production sources are single 1.4-7.4 MB base64 blobs, one with
    # line wrapping. A 400 KB cap silently dropped all three.
    uris = ["vless://%s@h%d.example:443#AE" % (UUID, i) for i in range(6000)]
    blob = base64.b64encode("\n".join(uris).encode()).decode()
    wrapped = "\n".join(blob[i:i + 76] for i in range(0, len(blob), 76))
    got = cr.expand_body(wrapped)
    assert len(blob) > 400000
    assert len(got) == len(uris)
    assert got[0] == uris[0] and got[-1] == uris[-1]


def test_verified_pool_survives_between_runs():
    conn = state.connect(":memory:")
    def node(i, cc):
        return {"key": "vless://n%d@h:443" % i, "uri": "vless://n%d@h:443#%s" % (i, cc),
                "endpoint": "vless|h|443|n%d" % i, "scheme": "vless", "host": "h",
                "port": 443, "cred_hash": "n%d" % i, "claimed_cc": cc, "source": "test"}
    fresh, stale = node(1, "AE"), node(2, "OM")
    state.upsert_many(conn, [fresh, stale], now=1000)
    state.record(conn, fresh["key"], ok=True, now=1000, latency_ms=40, exit_cc="AE")
    state.record(conn, stale["key"], ok=True, now=1000 - 25 * 3600,
                 latency_ms=50, exit_cc="OM")
    got = cr.add_verified_pool(conn, [], now=1000 + 60)
    assert [r[0] for r in got] == [fresh["uri"]]
    assert got[0][1] == "AE" and got[0][5] == "verified"
    # A different fragment is the same node: publish it once.
    same = [fresh["uri"] + "#other", "AE", "vless", 40, "test", "verified"]
    assert len(cr.add_verified_pool(conn, [same], now=1000 + 60)) == 1


def test_write_feed_exposes_state_counters():
    old_out = cr.OUT
    cr.OUT = tempfile.mkdtemp()
    try:
        conn = state.connect(":memory:")
        it = {
            "key": "vless://x@h:443", "uri": "vless://x@h:443#AE",
            "endpoint": "vless|h|443|x", "scheme": "vless", "host": "h",
            "port": 443, "cred_hash": "x", "claimed_cc": "AE", "source": "test",
        }
        state.upsert_many(conn, [it], now=1000)
        state.record(conn, it["key"], ok=True, now=1000, latency_ms=50,
                     exit_ip="1.1.1.1", exit_cc="AE")
        stats = {r["cc"]: r for r in state.country_stats(conn)}
        data = cr.write_feed(
            [[it["uri"], "AE", "vless", 50, "test", "stable"]],
            {"raw": 1, "unique": 1, "tested": 1, "tcp_alive": 1, "passed": 1,
             "duration": 1, "state_nodes": 1, "state_tested": 1, "state_verified": 1},
            {"test": 1}, stats)
        assert data["stats"]["state_nodes"] == 1
        assert data["countries"][0]["tested"] == 1
        assert data["countries"][0]["verified"] == 1
        assert data["countries"][0]["stable"] == 0
        assert data["files"]["stable"] == 1
        assert os.path.exists(os.path.join(cr.OUT, "stable.txt"))
        assert len(data["feed_sha256"]) == 64
        assert data["tiers"] == {"stable": 1, "verified": 0, "reachable": 0}
    finally:
        cr.OUT = old_out


def test_recheck_sample_is_deterministic_and_hash_matches():
    import recheck

    rows = [["vless://%d@h:443#%s" % (i, "US"), "US", "vless", 10, "s", "verified"]
            for i in range(50)]
    digest = recheck.feed_hash(rows)
    a = recheck.sample(rows, 10, digest)
    b = recheck.sample(rows, 10, digest)
    assert [r[0] for r in a] == [r[0] for r in b]
    assert len(a) == 10
    assert {r[0] for r in a} <= {r[0] for r in rows}
    assert digest != recheck.feed_hash(rows[:49])
