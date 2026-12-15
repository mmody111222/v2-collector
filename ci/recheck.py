#!/usr/bin/env python3
"""Independent recheck of the published feed.

This is not the collector's test path:

- it reads the *published* rows, not the collected candidates;
- it samples by a seed derived from the feed hash, so the sample is
  reproducible and independent of collection order;
- it runs one Xray process per node instead of a 50-node batch;
- it requests a different URL (`www.gstatic.com/generate_204`).

It reports recall (share of sampled rows that still pass) and exit-country
disagreements. Findings go to `out/recheck.json`, which the collector never
writes.

Usage: python ci/recheck.py [--sample 40] [--feed out] [--url URL]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import collect_real as cr  # outbound() and curl helpers only

TARGET = "https://www.gstatic.com/generate_204"


def feed_hash(rows: list[list]) -> str:
    h = hashlib.sha256()
    for uri in sorted(r[0] for r in rows):
        h.update(uri.encode())
        h.update(b"\n")
    return h.hexdigest()


def sample(rows: list[list], k: int, seed: str) -> list[list]:
    def rank(r):
        return hashlib.sha1((seed + r[0]).encode()).hexdigest()

    return sorted(rows, key=rank)[:k]


def test_one(uri: str) -> dict:
    port = 39500 + (int(hashlib.sha1(uri.encode()).hexdigest()[:6], 16) % 400)
    cfg = {
        "log": {"loglevel": "none"},
        "inbounds": [{"tag": "i", "listen": "127.0.0.1", "port": port,
                      "protocol": "socks", "settings": {"udp": False}}],
        "outbounds": [],
        "routing": {"rules": [{"type": "field", "inboundTag": ["i"], "outboundTag": "o"}]},
    }
    try:
        ob = cr.outbound(uri)
    except Exception:
        return {"ok": False, "error": "unsupported"}
    ob["tag"] = "o"
    cfg["outbounds"] = [ob]

    path = os.path.join(tempfile.gettempdir(), "recheck-%d.json" % port)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f)

    proc = subprocess.Popen([cr.XRAY, "run", "-c", path],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            time.sleep(0.1)
            if proc.poll() is not None:
                return {"ok": False, "error": "xray-start"}
            try:
                import socket
                socket.create_connection(("127.0.0.1", port), 0.1).close()
                break
            except OSError:
                continue
        body, ms = cr.curl_through(port, TARGET, 6)
        if not ms:
            return {"ok": False, "error": "timeout"}
        trace, _ = cr.curl_through(port, "http://cp.cloudflare.com/cdn-cgi/trace", 5)
        loc = ""
        for line in trace.splitlines():
            if line.startswith("loc="):
                loc = line.split("=", 1)[1].strip()
        return {"ok": True, "ms": ms, "exit_cc": loc or "XX"}
    finally:
        proc.kill()
        try:
            os.remove(path)
        except OSError:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--feed", default="out")
    ap.add_argument("--url", default="")
    ap.add_argument("--sample", type=int, default=40)
    args = ap.parse_args()

    if args.url:
        rows = json.loads(cr.fetch(args.url)[1])
    else:
        with open(os.path.join(args.feed, "configs.json"), encoding="utf-8") as f:
            rows = json.load(f)

    digest = feed_hash(rows)
    picks = sample(rows, args.sample, digest)
    results = []
    for r in picks:
        res = test_one(r[0])
        claimed = r[1] if len(r) > 1 else "XX"
        res["claimed_cc"] = claimed
        res["disagrees"] = bool(res.get("ok") and res.get("exit_cc")
                                and claimed not in ("XX", "")
                                and res["exit_cc"] != claimed)
        results.append(res)

    passed = sum(1 for r in results if r.get("ok"))
    by_cc: dict[str, int] = {}
    for r in results:
        if r.get("ok"):
            by_cc[r["exit_cc"]] = by_cc.get(r["exit_cc"], 0) + 1
    out = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "feed_sha256": digest,
        "rows": len(rows),
        "sample": len(picks),
        "passed": passed,
        "recall": round(passed / len(picks), 4) if picks else 0.0,
        "disagreements": sum(1 for r in results if r["disagrees"]),
        "by_exit_cc": dict(sorted(by_cc.items(), key=lambda kv: -kv[1])),
        "target": TARGET,
        "results": results,
    }
    os.makedirs(args.feed, exist_ok=True)
    with open(os.path.join(args.feed, "recheck.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("recheck: %d/%d still pass (recall %.1f%%), %d exit-country mismatches, feed %s"
          % (passed, len(picks), 100.0 * out["recall"], out["disagreements"], digest[:12]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
