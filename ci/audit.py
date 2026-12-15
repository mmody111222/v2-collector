#!/usr/bin/env python3
"""Funnel + country-supply audit for the collector.

Read-only: fetches sources.txt, parses every candidate it can, dedups, and
writes FUNNEL.md + audit.json. It does not publish or modify the feed.

Usage:
    python ci/audit.py [--sources sources.txt] [--out .] [--live URL]
"""
from __future__ import annotations

import argparse
import base64
import collections
import concurrent.futures
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import urllib.parse

import requests

try:
    import pycountry
except Exception:  # pragma: no cover
    pycountry = None

UA = "Mozilla/5.0 (compatible; v2-collector-audit/1.0)"
SCHEMES = ("vmess", "vless", "trojan", "ss", "ssr", "hysteria2", "hy2",
           "tuic", "anytls", "ssh", "wireguard", "socks", "http")
# Negative lookbehind prevents ss:// matching the tail of vless://.
URI_RE = re.compile(
    r"(?<![A-Za-z0-9+.-])(?:" + "|".join(SCHEMES) + r")://[^\s\"'<>\\]+"
)
B64_RE = re.compile(r"[A-Za-z0-9+/=_-]{80,}")
FLAG_RE = re.compile(r"[\U0001F1E6-\U0001F1FF]{2}")
CC_TOKEN_RE = re.compile(r"(?:^|[\s\[\(\|_\-])([A-Z]{2})(?:$|[\s\]\)\|_\-])")

ISO2 = set()
NAME2CC = {}
# Two-letter tokens that are protocol/transport words, not countries.
CC_BLOCK = {"SS", "CF", "WS", "NA"}
if pycountry:
    for c in pycountry.countries:
        ISO2.add(c.alpha_2)
        NAME2CC[c.name.lower()] = c.alpha_2
        for alias in getattr(c, "official_name", "") and [c.official_name] or []:
            NAME2CC[alias.lower()] = c.alpha_2
        for alias in getattr(c, "common_name", "") and [c.common_name] or []:
            NAME2CC[alias.lower()] = c.alpha_2

# Common Arabic + short names seen in remarks.
NAME2CC.update({
    "مصر": "EG", "السعودية": "SA", "المملكة العربية السعودية": "SA",
    "الإمارات": "AE", "الامارات": "AE", "دبي": "AE", "أبوظبي": "AE",
    "الكويت": "KW", "قطر": "QA", "البحرين": "BH", "عمان": "OM",
    "الأردن": "JO", "العراق": "IQ", "المغرب": "MA", "الجزائر": "DZ",
    "تونس": "TN", "تركيا": "TR", "ايران": "IR", "إيران": "IR",
    "usa": "US", "united states": "US", "america": "US",
    "uk": "GB", "united kingdom": "GB", "england": "GB",
    "germany": "DE", "netherlands": "NL", "france": "FR",
    "japan": "JP", "singapore": "SG", "hong kong": "HK",
    "south korea": "KR", "korea": "KR", "russia": "RU",
    "turkey": "TR", "india": "IN", "brazil": "BR",
    "canada": "CA", "australia": "AU", "finland": "FI",
    "sweden": "SE", "switzerland": "CH", "austria": "AT",
    "poland": "PL", "estonia": "EE", "italy": "IT", "spain": "ES",
})
# Longest names first so "united kingdom" wins over "kingdom".
NAME_KEYS = sorted(NAME2CC, key=len, reverse=True)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def cc_from_text(text: str) -> str | None:
    """Return an ISO2 code hinted by a remark, or None."""
    if not text:
        return None
    s = html.unescape(text)
    m = FLAG_RE.search(s)
    if m:
        cc = "".join(chr(ord(ch) - 0x1F1E6 + 65) for ch in m.group(0))
        if cc in ISO2:
            return cc
    head = s[:120]
    for m in CC_TOKEN_RE.finditer(head.upper()):
        if m.group(1) in ISO2 and m.group(1) not in CC_BLOCK:
            return m.group(1)
    low = head.lower()
    for name in NAME_KEYS:
        if len(name) < 4:
            continue
        if name in low:
            return NAME2CC[name]
    return None


def cc_from_source(url: str) -> str | None:
    path = urllib.parse.urlparse(url).path
    m = re.search(r"/(?:Countries|Splitted-By-Country)/([A-Za-z]{2})\.txt$", path)
    if m and m.group(1).upper() in ISO2:
        return m.group(1).upper()
    stem = os.path.basename(path)
    m = re.match(r"([A-Za-z]{2})\.txt$", stem)
    if m and m.group(1).upper() in ISO2:
        return m.group(1).upper()
    return cc_from_text(stem.replace(".txt", "").replace("_", " "))


def b64_decode(s: str) -> str | None:
    s = re.sub(r"\s+", "", s)
    if len(s) < 8:
        return None
    s += "=" * (-len(s) % 4)
    for fn in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            return fn(s).decode("utf-8", "replace")
        except Exception:
            continue
    return None


def b64_maybe(s: str) -> str | None:
    out = b64_decode(s)
    return out if out and "://" in out else None


def expand(body: str) -> list[str]:
    """Extract proxy URIs from plain text, HTML, and base64 blobs."""
    body = html.unescape(body.replace("&amp;", "&"))
    found = URI_RE.findall(body)
    for tok in B64_RE.findall(body):
        dec = b64_maybe(tok)
        if dec:
            found.extend(URI_RE.findall(dec))
    stripped = re.sub(r"\s+", "", body)
    if 100 < len(stripped) < 8_000_000 and not URI_RE.search(stripped):
        dec = b64_maybe(stripped)
        if dec:
            found.extend(URI_RE.findall(dec))
    return found


def fetch(url: str) -> tuple[str, str, str]:
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=45)
        return url, r.text if r.ok else "", str(r.status_code)
    except Exception as e:
        return url, "", type(e).__name__


def parse_uri(uri: str) -> dict | None:
    raw = uri.strip()
    scheme = raw.split("://", 1)[0].lower()
    if scheme == "hy2":
        scheme = "hysteria2"
    out = {"scheme": scheme, "uri": raw, "host": "", "port": 0,
           "cred": "", "claimed": None, "remark": ""}
    try:
        if scheme == "vmess":
            j = json.loads(b64_decode(raw[8:]) or "")
            out["host"] = str(j.get("add") or "")
            out["port"] = int(j.get("port") or 0)
            out["cred"] = str(j.get("id") or "")
            out["remark"] = str(j.get("ps") or "")
        else:
            u = urllib.parse.urlparse(raw)
            out["host"] = u.hostname or ""
            out["port"] = u.port or 0
            out["cred"] = urllib.parse.unquote(u.username or "")
            out["remark"] = urllib.parse.unquote(u.fragment or "")
            if scheme == "ss" and not out["host"]:
                rest = raw[5:].split("#", 1)[0].split("?", 1)[0]
                dec = b64_maybe(rest)
                if dec and "@" in dec:
                    mp, hp = dec.rsplit("@", 1)
                    out["host"], _, p = hp.rpartition(":")
                    out["port"] = int(p or 0)
                    out["cred"] = mp.split(":", 1)[-1]
    except Exception:
        return None
    if not out["host"] or not (0 < out["port"] < 65536):
        return None
    out["claimed"] = cc_from_text(out["remark"])
    return out


def canonical(uri: str) -> str:
    return uri.split("#", 1)[0]


def endpoint_key(p: dict) -> str:
    cred = hashlib.sha1(p["cred"].encode()).hexdigest()[:10]
    host = p["host"].lower().strip("[]")
    return f'{p["scheme"]}|{host}|{p["port"]}|{cred}'


def load_live(url: str) -> dict:
    try:
        r = requests.get(url, timeout=30)
        d = r.json()
        return {c["code"]: c["count"] for c in d.get("countries", [])}
    except Exception as e:
        log("live data unavailable:", e)
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default="sources.txt")
    ap.add_argument("--out", default=".")
    ap.add_argument("--live", default="https://v2-collector.pages.dev/data.json")
    args = ap.parse_args()

    urls = [l.strip() for l in open(args.sources, encoding="utf-8").read().splitlines()
            if l.strip() and not l.strip().startswith("#")]
    log(f"sources: {len(urls)}")

    results: list[tuple[str, str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        for row in ex.map(fetch, urls):
            results.append(row)
    log("fetched")

    per_source = {}
    by_canonical: dict[str, dict] = {}
    raw_total = 0
    parseable_total = 0
    unparsed_schemes = collections.Counter()
    for url, body, status in results:
        src_cc = cc_from_source(url)
        candidates = expand(body) if body else []
        parsed = []
        schemes = collections.Counter()
        for u in candidates:
            p = parse_uri(u)
            if not p:
                unparsed_schemes[u.split("://", 1)[0].lower()] += 1
                continue
            schemes[p["scheme"]] += 1
            p["source"] = url
            p["source_cc"] = src_cc
            parsed.append(p)
        raw_total += len(candidates)
        parseable_total += len(parsed)
        new = 0
        for p in parsed:
            k = canonical(p["uri"])
            if k in by_canonical:
                by_canonical[k]["dups"] += 1
                continue
            p["dups"] = 0
            p["cc"] = p["claimed"] or src_cc or "XX"
            by_canonical[k] = p
            new += 1
        per_source[url] = {
            "status": status,
            "bytes": len(body),
            "raw": len(candidates),
            "parseable": len(parsed),
            "unique_new": new,
            "schemes": dict(schemes),
            "countries": len({p["claimed"] or src_cc for p in parsed
                              if (p["claimed"] or src_cc)}),
            "source_cc": src_cc,
        }
        log(f'{status} raw={len(candidates):6d} new={new:6d} {url[-70:]}')

    unique = list(by_canonical.values())
    scheme_counts = collections.Counter(p["scheme"] for p in unique)
    cc_counts = collections.Counter(p["cc"] for p in unique)
    endpoints = {endpoint_key(p) for p in unique}
    live = load_live(args.live)

    # Gap classification for countries that have supply or verified nodes.
    gaps = {}
    for cc in set(cc_counts) | set(live):
        if cc == "XX":
            continue
        supply = cc_counts.get(cc, 0)
        verified = live.get(cc, 0)
        if verified:
            gaps[cc] = "covered"
        elif supply:
            gaps[cc] = "sampling_gap"
        else:
            gaps[cc] = "supply_gap"

    audit = {
        "generated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "sources_total": len(urls),
        "sources_answered": sum(1 for _, b, _ in results if b),
        "raw": raw_total,
        "parseable": parseable_total,
        "unparsed": raw_total - parseable_total,
        "unparsed_schemes": dict(unparsed_schemes),
        "unique": len(unique),
        "unique_endpoints": len(endpoints),
        "duplicate_rate": round(1 - len(unique) / raw_total, 4) if raw_total else 0,
        "schemes": dict(scheme_counts),
        "countries_supply": dict(cc_counts),
        "verified": live,
        "gaps": gaps,
        "per_source": per_source,
        "top_supply": cc_counts.most_common(60),
    }
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "audit.json"), "w", encoding="utf-8") as f:
        json.dump(audit, f, ensure_ascii=False, indent=1)

    # ---- FUNNEL.md ----
    L = []
    L.append("# Funnel Audit")
    L.append("")
    L.append(f"Generated: `{audit['generated']}`")
    L.append("")
    L.append("## Totals")
    L.append("")
    L.append("| stage | count |")
    L.append("|---|---:|")
    L.append(f"| sources answered | {audit['sources_answered']} / {audit['sources_total']} |")
    L.append(f"| raw URIs | {raw_total:,} |")
    L.append(f"| parseable | {parseable_total:,} |")
    L.append(f"| unparsed | {raw_total - parseable_total:,} |")
    L.append(f"| unique URIs | {len(unique):,} |")
    L.append(f"| unique endpoints | {len(endpoints):,} |")
    L.append(f"| duplicate rate | {audit['duplicate_rate']:.1%} |")
    L.append("")
    sampling_n = sum(1 for g in gaps.values() if g == "sampling_gap")
    covered_n = sum(1 for g in gaps.values() if g == "covered")
    L.append("## Headline")
    L.append("")
    L.append(f"- {len(unique):,} unique configs collapse to {len(endpoints):,} endpoints.")
    L.append(f"- {covered_n} countries are verified; {sampling_n} countries have claimed supply but 0 verified.")
    L.append(f"- {cc_counts.get('XX', 0):,} configs ({cc_counts.get('XX', 0) / len(unique):.0%}) have no country claim.")
    L.append("")
    L.append("## Schemes")
    L.append("")
    L.append("| scheme | unique |")
    L.append("|---|---:|")
    for s, n in scheme_counts.most_common():
        L.append(f"| {s} | {n:,} |")
    L.append("")
    if unparsed_schemes:
        L.append("### Unparsed by scheme")
        L.append("")
        L.append("| scheme | dropped |")
        L.append("|---|---:|")
        for s, n in unparsed_schemes.most_common():
            L.append(f"| {s} | {n:,} |")
        L.append("")
    L.append("## Country supply vs verified")
    L.append("")
    L.append("| country | supply | verified | gap |")
    L.append("|---|---:|---:|---|")
    for cc, n in cc_counts.most_common(60):
        if cc == "XX":
            continue
        L.append(f"| {cc} | {n:,} | {live.get(cc, 0):,} | {gaps.get(cc, '')} |")
    L.append("")
    sampling = sorted(((cc, cc_counts[cc]) for cc, g in gaps.items()
                       if g == "sampling_gap"), key=lambda x: -x[1])
    L.append(f"### Sampling gaps: {len(sampling)} countries with supply but 0 verified")
    L.append("")
    if sampling:
        L.append("| country | supply |")
        L.append("|---|---:|")
        for cc, n in sampling[:80]:
            L.append(f"| {cc} | {n:,} |")
    L.append("")
    L.append("## MENA / Gulf focus")
    L.append("")
    L.append("| country | supply | verified | gap |")
    L.append("|---|---:|---:|---|")
    for cc in ("AE", "SA", "EG", "QA", "KW", "OM", "BH", "JO", "IQ", "MA", "DZ", "TN", "TR", "IR"):
        if cc_counts.get(cc) or live.get(cc):
            L.append(f"| {cc} | {cc_counts.get(cc, 0):,} | {live.get(cc, 0):,} | {gaps.get(cc, '')} |")
    L.append("")
    L.append("> Claimed country comes from the remark/source path. It is a prior, not proof.")
    L.append("> `XX` = no usable claim; it needs server-IP GeoIP or active exit-IP checks.")
    L.append("")
    L.append("## Source yield")
    L.append("")
    L.append("> `unique new` is marginal in `sources.txt` order; it measures overlap, not absolute quality.")
    L.append("")
    L.append("| source | raw | parseable | unique new | countries |")
    L.append("|---|---:|---:|---:|---:|")
    for url, s in sorted(per_source.items(), key=lambda kv: -kv[1]["unique_new"])[:25]:
        L.append(f"| `{url[-90:]}` | {s['raw']:,} | {s['parseable']:,} | {s['unique_new']:,} | {s['countries']} |")
    L.append("")
    L.append("### Zero-yield sources")
    L.append("")
    zero = [u for u, s in per_source.items() if s["unique_new"] == 0]
    for url in zero[:40]:
        L.append(f"- `{url}` (status {per_source[url]['status']}, raw {per_source[url]['raw']})")
    if not zero:
        L.append("- none")
    L.append("")
    with open(os.path.join(args.out, "FUNNEL.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))

    print(json.dumps({k: audit[k] for k in
                      ("raw", "unique", "unique_endpoints", "duplicate_rate",
                       "schemes", "sources_answered")}, ensure_ascii=False))
    print(f"wrote {os.path.join(args.out, 'FUNNEL.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
