# Collector internals

## Funnel audit

```bash
python -m pip install -r ci/requirements-audit.txt
python ci/audit.py --out .
```

Writes `FUNNEL.md` and `audit.json`. The audit is read-only: it fetches
`sources.txt`, parses every candidate, dedups by canonical URI, and compares
claimed country supply with the live feed.

## Persistent state

`ci/state.py` stores one row per canonical config in SQLite:

- `first_seen`, `last_seen`, `last_tested`, `last_ok`
- `passes`, `fails`, `next_test`, `tier`
- `claimed_cc`, `exit_cc`, `exit_ip`, `asn`
- `latency_ms`, `throughput_kbps`, `vantage`

`state.pick()` uses country water-filling. Every country gets a first quota.
Countries with zero verified nodes get a larger gap quota. The rest is filled
one node per country per round, so a large US/DE pool cannot take the budget.
`explore` reserves a share of the budget for configs with no country claim:
their exit country is unknown, so they are the only way to reach a country
that publishes no claims at all.

`collect_real.py` uses it when `USE_STATE=1`:

1. Parse and upsert every unique config.
2. Pick a country-diverse pool (`POOL_CAP`) with `EXPLORE` of it unclaimed.
3. TCP-prefilter the pool, preserving order.
4. Real-test up to `REAL_CAP` with Xray.
5. Record pass/fail, exit country, latency, and tier.
6. Publish verified rows, a `stable.txt` subset (3 passes in 24h), and
   per-country `tested` / `verified` counters. The feed also carries every node
   that passed in the last 24h, so a run that tests fewer nodes does not shrink
   the feed.

The workflow caches `state/` between runs. Do not commit the DB.

`POOL_CAP` must be large enough to survive the TCP prefilter (about 13% pass).
At `REAL_CAP=3600`, `POOL_CAP=28000` leaves the real tester with a full queue.
The TCP pass stops as soon as `REAL_CAP` nodes are open, so a high-yield pool
does not spend time on the tail.

## Independent recheck

`ci/recheck.py` reads the published `configs.json` and re-tests a sample:

- sample order is `sha1(feed_sha256 + uri)`, so it is reproducible;
- one Xray process per node instead of the collector's 50-node batches;
- different probe URL (`www.gstatic.com/generate_204`).

It writes `out/recheck.json` with recall, exit-country mismatches, and a
per-exit-country histogram. The same runner location is used, so this measures
feed decay and claim accuracy, not a second network vantage point.

## Tests

```bash
python -m pytest ci/test_state.py ci/test_collect.py
```

Without pytest, call the `test_*` functions directly.
