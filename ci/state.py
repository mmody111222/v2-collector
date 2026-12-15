#!/usr/bin/env python3
"""Persistent node state for the collector.

One SQLite row per canonical config. The row survives runs, so the tester can
retest stale nodes instead of rediscovering the same 238 servers every 3 hours.
"""
from __future__ import annotations

import os
import sqlite3
import time
from typing import Iterable, Iterator

DEFAULT_DB = os.environ.get("STATE_DB", os.path.join("state", "collector.db"))
CANARY_SECONDS = 6 * 3600
STABLE_SECONDS = 24 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    key             TEXT PRIMARY KEY,
    uri             TEXT NOT NULL,
    endpoint        TEXT NOT NULL,
    scheme          TEXT NOT NULL,
    host            TEXT NOT NULL,
    port            INTEGER NOT NULL,
    cred_hash       TEXT NOT NULL,
    claimed_cc      TEXT,
    source          TEXT,
    first_seen      INTEGER NOT NULL,
    last_seen       INTEGER NOT NULL,
    last_tested     INTEGER,
    last_ok         INTEGER,
    attempts        INTEGER NOT NULL DEFAULT 0,
    passes          INTEGER NOT NULL DEFAULT 0,
    fails           INTEGER NOT NULL DEFAULT 0,
    next_test       INTEGER,
    exit_ip         TEXT,
    exit_cc         TEXT,
    asn             TEXT,
    latency_ms      INTEGER,
    throughput_kbps INTEGER,
    vantage         TEXT,
    last_error      TEXT,
    tier            TEXT NOT NULL DEFAULT 'new'
);
CREATE INDEX IF NOT EXISTS idx_due ON nodes (last_tested, next_test, fails);
CREATE INDEX IF NOT EXISTS idx_cc  ON nodes (claimed_cc, tier);
CREATE INDEX IF NOT EXISTS idx_endpoint ON nodes (endpoint);
"""


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or DEFAULT_DB
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    # Cached DBs predate last_error; CREATE TABLE IF NOT EXISTS will not add it.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(nodes)")}
    if "last_error" not in cols:
        conn.execute("ALTER TABLE nodes ADD COLUMN last_error TEXT")
    return conn


def upsert_many(conn: sqlite3.Connection, items: Iterable[dict], now: int | None = None) -> int:
    """Insert new keys, refresh last_seen/source/claim on existing keys."""
    now = int(now or time.time())
    rows = []
    for it in items:
        rows.append((
            it["key"], it["uri"], it["endpoint"], it["scheme"], it["host"],
            int(it["port"]), it["cred_hash"], (it.get("claimed_cc") or None),
            it.get("source"), now, now,
        ))
    if not rows:
        return 0
    before = conn.total_changes
    conn.executemany(
        """INSERT INTO nodes
           (key, uri, endpoint, scheme, host, port, cred_hash, claimed_cc,
            source, first_seen, last_seen)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET
             uri        = excluded.uri,
             endpoint   = excluded.endpoint,
             last_seen  = excluded.last_seen,
             source     = excluded.source,
             claimed_cc = COALESCE(nodes.claimed_cc, excluded.claimed_cc)""",
        rows,
    )
    conn.commit()
    return conn.total_changes - before


def _cc_verified(conn: sqlite3.Connection) -> dict[str, int]:
    out = {}
    for r in conn.execute(
        """SELECT COALESCE(exit_cc, claimed_cc, 'XX') AS cc,
                  SUM(CASE WHEN tier IN ('verified','stable') THEN 1 ELSE 0 END) AS n
           FROM nodes GROUP BY 1"""
    ):
        out[r["cc"]] = int(r["n"] or 0)
    return out


def pick(conn: sqlite3.Connection, budget: int, now: int | None = None,
         quota: int = 3, gap_quota: int = 10, explore: float = 0.0) -> list[dict]:
    """Choose due nodes with country water-filling.

    1. Give every country up to `quota` due nodes, starting with countries that
       have zero verified nodes.
    2. Keep filling zero-verified countries up to `gap_quota`, so a low-yield
       country is not starved by the US/DE pool.
    3. Spend `explore` of the budget on nodes with no country claim ("XX").
       Their exit country is unknown, so a share of them is a lottery ticket
       for a country that has no claimed supply at all.
    4. Spend the rest by priority: never tested first, then fewest failures,
       then oldest test.
    """
    now = int(now or time.time())
    canary = now - CANARY_SECONDS
    limit = max(budget * 30, 2000)
    rows = [dict(r) for r in conn.execute(
        """SELECT key, uri, endpoint, scheme, host, port, claimed_cc, exit_cc, source, tier,
                  last_tested, fails, next_test
           FROM nodes
           WHERE last_tested IS NULL
              OR (next_test IS NOT NULL AND next_test <= ?)
              OR (tier IN ('verified','stable') AND last_tested <= ?)
           ORDER BY CASE WHEN last_tested IS NULL THEN 0 ELSE 1 END,
                    fails ASC,
                    COALESCE(next_test, 0) ASC,
                    COALESCE(last_tested, 0) ASC
           LIMIT ?""", (now, canary, limit))]

    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r.get("exit_cc") or r.get("claimed_cc") or "XX", []).append(r)

    verified = _cc_verified(conn)
    # Unknown country ("XX") goes last: a real country code is a better bet.
    order = sorted(groups, key=lambda cc: (cc == "XX", verified.get(cc, 0),
                                           -len(groups[cc]), cc))

    out: list[dict] = []
    used: set[str] = set()
    for level in range(quota):
        for cc in order:
            bucket = groups[cc]
            if len(bucket) > level:
                r = bucket[level]
                if r["key"] not in used:
                    out.append(r)
                    used.add(r["key"])
                if len(out) >= budget:
                    return out[:budget]

    for level in range(quota, gap_quota):
        for cc in order:
            if verified.get(cc, 0) > 0:
                continue
            bucket = groups[cc]
            if len(bucket) > level:
                r = bucket[level]
                if r["key"] not in used:
                    out.append(r)
                    used.add(r["key"])
                if len(out) >= budget:
                    return out[:budget]

    # Reserve a measured share for configs with no country claim. Without this,
    # water-filling reaches "XX" last and the largest group in the pool is never
    # tested.
    if explore > 0 and "XX" in groups:
        target = int(budget * explore)
        # The country passes may already have taken a few "XX" nodes; count
        # them so `explore` is the overall share, not an extra share.
        taken = sum(1 for r in groups["XX"] if r["key"] in used)
        for r in groups["XX"]:
            if taken >= target:
                break
            if r["key"] in used:
                continue
            out.append(r)
            used.add(r["key"])
            taken += 1

    # Keep water-filling one node per country per round. This prevents a large
    # US/DE pool from taking the whole budget after the gap pass.
    level = gap_quota
    while len(out) < budget:
        added = False
        for cc in order:
            bucket = groups[cc]
            if len(bucket) > level:
                r = bucket[level]
                if r["key"] not in used:
                    out.append(r)
                    used.add(r["key"])
                    added = True
                if len(out) >= budget:
                    return out[:budget]
        if not added:
            break
        level += 1
    return out[:budget]


def _tier(passes: int, fails: int, ok: bool, last_ok: int | None, now: int) -> str:
    if passes >= 3 and fails < 3 and last_ok and now - last_ok <= STABLE_SECONDS:
        return "stable"
    if ok:
        return "verified"
    if fails >= 3 and (last_ok is None or now - last_ok > CANARY_SECONDS):
        return "dead"
    return "candidate"


def record(conn: sqlite3.Connection, key: str, ok: bool, now: int | None = None,
           latency_ms: int | None = None, throughput_kbps: int | None = None,
           exit_ip: str | None = None, exit_cc: str | None = None,
           asn: str | None = None, vantage: str | None = None,
           error: str | None = None, commit: bool = True) -> str | None:
    now = int(now or time.time())
    row = conn.execute(
        "SELECT attempts, passes, fails, last_ok FROM nodes WHERE key=?", (key,)
    ).fetchone()
    if not row:
        return None
    passes = int(row["passes"]) + (1 if ok else 0)
    # `fails` is the consecutive-failure counter; a pass resets it.
    fails = 0 if ok else int(row["fails"]) + 1
    attempts = int(row["attempts"]) + 1
    last_ok = now if ok else row["last_ok"]
    # 1h, 2h, 4h ... capped at 64h for failures; 6h for passes.
    backoff = 6 * 3600 if ok else min(2 ** max(0, fails - 1), 64) * 3600
    tier = _tier(passes, fails, ok, last_ok, now)
    conn.execute(
        """UPDATE nodes SET
             attempts=?, passes=?, fails=?, last_tested=?, last_ok=?,
             next_test=?, tier=?,
             latency_ms=COALESCE(?, latency_ms),
             throughput_kbps=COALESCE(?, throughput_kbps),
             exit_ip=COALESCE(?, exit_ip),
             exit_cc=COALESCE(?, exit_cc),
             asn=COALESCE(?, asn),
             vantage=COALESCE(?, vantage),
             last_error=?
           WHERE key=?""",
        (attempts, passes, fails, now, last_ok, now + backoff, tier,
         latency_ms, throughput_kbps, exit_ip, exit_cc, asn, vantage, error, key),
    )
    if commit:
        conn.commit()
    return tier


def country_stats(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT COALESCE(exit_cc, claimed_cc, 'XX') AS cc,
                  COUNT(*) AS supply,
                  SUM(CASE WHEN last_tested IS NOT NULL THEN 1 ELSE 0 END) AS tested,
                  SUM(CASE WHEN tier IN ('verified','stable') THEN 1 ELSE 0 END) AS verified,
                  SUM(CASE WHEN tier='stable' THEN 1 ELSE 0 END) AS stable,
                  MIN(CASE WHEN tier IN ('verified','stable') THEN latency_ms END) AS best_ms,
                  MAX(last_ok) AS last_ok
           FROM nodes GROUP BY 1 ORDER BY verified DESC, supply DESC"""
    )
    return [dict(r) for r in rows]


if __name__ == "__main__":
    c = connect()
    print("%-4s %8s %8s %8s %8s" % ("cc", "supply", "tested", "verified", "stable"))
    for r in country_stats(c):
        print("%-4s %8d %8d %8d %8d" % (
            r["cc"], r["supply"], r["tested"], r["verified"], r["stable"]))
