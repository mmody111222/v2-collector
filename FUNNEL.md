# Funnel Audit

Generated: `2026-12-15T11:13:31+00:00`

## Totals

| stage | count |
|---|---:|
| sources answered | 61 / 63 |
| raw URIs | 218,705 |
| parseable | 215,293 |
| unparsed | 3,412 |
| unique URIs | 86,624 |
| unique endpoints | 55,258 |
| duplicate rate | 60.4% |

## Headline

- 86,624 unique configs collapse to 55,258 endpoints.
- 25 countries are verified; 93 countries have claimed supply but 0 verified.
- 50,495 configs (58%) have no country claim.

## Decisions taken from this audit

- **No new sources yet.** Existing supply is 55,258 unique endpoints against a
  2,400-node test budget. The bottleneck is allocation, not intake.
- **No sing-box engine yet.** Xray already covers 99.3% of unique configs.
  Hysteria2 (615), TUIC (15), and AnyTLS (6) together are 0.7% of supply; the
  marginal country yield does not justify a second test engine. Revisit only if
  the unclaimed-config experiment shows those protocols carry scarce countries.
- **Allocation is country-aware and persistent** (`ci/state.py`), not a shuffle.
- **Unclaimed configs get a measured share** (`EXPLORE=0.05`). They are 58% of
  supply and the only route to a country that publishes no claims. Their exit
  country is recorded, so the next run can allocate them for real. The 0.15
  test on the local snapshot found no new country from unclaimed configs (all 15
  exit countries also had claimed supply), so the share was cut.
- **Claims are not trusted as truth.** The live feed shows AE-claimed configs
  exiting in NL. Allocation groups by measured `exit_cc` first and falls back
  to the claim only for untested nodes.
- **Rows carry tiers and a feed hash.** `data.json` publishes `feed_sha256` and
  stable/verified counts; `recheck.json` publishes an independent sample.

## Measured effect, same source list

Live feed before this change (`2026-12-15T10:58Z`, 2,400 tests, uniform shuffle):

| metric | live before |
|---|---:|
| unique | 83,113 |
| tested | 2,400 |
| live nodes | 238 |
| countries | 25 |

Local A/B with the new allocator (600 tests, 53/63 sources answered):

| metric | new |
|---|---:|
| unique | 62,296 |
| tested | 600 |
| live nodes | 133 |
| countries | 33 |

Country delta vs live: **+9** (`AE BG CN CZ GR MY SA TR ZA`), **-1** (`VN`).
`AE` and `SA` were verified with 600 tests, not 2,400.

Caveats: sources are fetched live, so the snapshot differs by minutes; the
local network passes 22% of real tests versus 10% on GitHub; and one quarter of
the test budget was used. This measures the allocator, not a promise of the
same number on CI.

The independent recheck of that feed sampled 40 published nodes and passed
40/40 minutes later. Four of the 40 (10%) exited a different country than the
feed said, so exit country is a per-test measurement, not a permanent property
of a node. Allocation groups by the latest measured exit for that reason.

Two measurements changed the design:

- **Claims are 45% accurate.** Of 93 tested configs with a country claim, 42
  exited in the claimed country and 51 did not. Allocation now groups by
  measured `exit_cc` first.
- **Unclaimed configs did not add countries at `EXPLORE=0.15`.** All 15 exit
  countries seen from unclaimed configs also had claimed supply. The share was
  cut to 0.05 and kept as a guard for when claimed supply is exhausted.

## CI validation (`2026-12-15T12:21Z`, first state run)

GitHub run `49537214385` completed in 10m44s with no restored cache.

| metric | live before (uniform, 2,400 tests) | CI state run (3,600 tests) |
|---|---:|---:|
| raw links | 179,953 | 142,934 |
| unique configs | 83,113 | 62,216 |
| real tests | 2,400 | 3,600 |
| passed real probe | — | 1,005 |
| HTTPS verified | 238 | 697 |
| verified countries | 25 | 38 |

- Verified countries rose by **13** (`25 -> 38`), and every published country
  has at least one verified node.
- First Gulf results: `AE = 10 verified (140 tested)`, `SA = 1 verified (7
  tested)`. `files.gulf4 = 11`.
- Independent recheck: **39/40 still pass (recall 97.5%)**, feed hash
  `5addb79079a1...`; 3/40 exit-country mismatches.
- 3,600 tests took 5m16s; HTTPS verification of 1,005 passes took 2m14s.
- `stable = 0` is expected on the first run: stability needs repeated passes in
  24h.
- `state_tested = 10,622` = 3,600 real candidates + 7,022 TCP-dead nodes
  recorded from the first three TCP chunks (4,978 of 12,000 open).

Caveat: this is not a clean allocator-only A/B. The CI vantage differs from
the live run, the budget is 50% larger, and the first CI pass lost source
supply to the base64 bug below.

### Supply bug found by comparing CI sources with the audit

CI's 53 answered sources summed to 142,934 raw links, but three production
sources that the audit decoded contributed 0 raw links:

| source | file | links after fix |
|---|---:|---:|
| `Leon406/SubCrawler/.../sub/share/vless` | 7.4 MB | 20,947 |
| `Surfboardv2ray/TGParse/.../splitted/mixed` | 2.6 MB | 7,704 |
| `Surfboardv2ray/Proxy-sorter/.../converted.txt` | 1.5 MB | 3,760 |

Cause: `ci/collect_real.py::b64_try` capped decoded blobs at 400 KB and did
not strip whitespace. All three sources are a single large base64 blob (one
with line wrapping). The audit's reader had no such cap. Fix: cap raised to
8 MB, whitespace stripped, URL-safe base64 tried, and pure-base64 bodies are
decoded once instead of twice.

Local measurement after the fix (all sources fetched, same parse and dedupe):

| supply | before fix | after fix | delta |
|---|---:|---:|---:|
| unique parsed configs | 62,811 | 83,789 | **+20,978 (+33%)** |
| unique endpoints | 39,137 | 53,494 | **+14,357 (+37%)** |
| claimed countries | 120 | 120 | 0 |

The three sources add depth (mostly vless) in countries that already have
claims; they add no new claimed countries. They do add claimed supply for
existing gaps: `IR +232`, `RU +172`, `TR +151`, `CN +6`, `SC +10`, `AU +8`,
`TW +9`, `AE +14`, `SA +2`, `BH +2`. Of their 32,411 links, 31,648 parse and
763 fail parsing. `MAX_UNIQUE=100000` leaves room for the larger pool, and
existing state rows are kept.

### Second CI run (fix deployed, cache restored)

GitHub run `49540357691` on `59276af` completed in 10m34s with restored state:

| metric | run 1 | run 2 |
|---|---:|---:|
| sources answered | 53 / 63 | 57 / 63 |
| raw links | 142,934 | 177,294 |
| unique configs | 62,216 | 83,710 |
| real tests | 3,600 | 3,600 |
| passed real probe | 1,005 | 907 |
| HTTPS verified this run | 697 | 624 |
| published pool | 697 | 1,321 |
| verified countries | 38 | 39 |

- Published pool grew to **1,321 verified servers in 39 countries**: all 697
  prior verified nodes stayed, plus 624 new ones. The one new country was `GE`.
- Independent recheck: **40/40 still pass (recall 100%)**, feed hash
  `35db3c63a661...`; 3/40 exit-country mismatches.
- Gulf: `AE = 10 verified (146 tested)`, `SA = 1 verified (7 tested)`;
  `gulf4 = 11`.
- `stable` is still 0: the tier requires 3 passes per node in 24h.
- Cumulative state: 83,727 nodes, 17,976 tested (includes TCP-dead counts),
  1,321 verified.

## Schemes

| scheme | unique |
|---|---:|
| vless | 46,543 |
| vmess | 22,790 |
| ss | 11,116 |
| trojan | 4,784 |
| wireguard | 700 |
| hysteria2 | 615 |
| http | 30 |
| socks | 25 |
| tuic | 15 |
| anytls | 6 |

### Unparsed by scheme

| scheme | dropped |
|---|---:|
| ss | 1,694 |
| vmess | 1,436 |
| ssr | 97 |
| vless | 88 |
| http | 50 |
| trojan | 32 |
| hysteria2 | 15 |

## Country supply vs verified

| country | supply | verified | gap |
|---|---:|---:|---|
| US | 15,269 | 63 | covered |
| DE | 3,899 | 19 | covered |
| NL | 2,096 | 24 | covered |
| IR | 1,383 | 0 | sampling_gap |
| GB | 1,142 | 11 | covered |
| FR | 1,138 | 21 | covered |
| CA | 960 | 14 | covered |
| RU | 889 | 0 | sampling_gap |
| HK | 842 | 4 | covered |
| SG | 800 | 15 | covered |
| JP | 685 | 10 | covered |
| FI | 632 | 14 | covered |
| SE | 582 | 10 | covered |
| TR | 459 | 0 | sampling_gap |
| PL | 441 | 5 | covered |
| VN | 431 | 1 | covered |
| KR | 351 | 4 | covered |
| CN | 338 | 0 | sampling_gap |
| SC | 327 | 0 | sampling_gap |
| CH | 247 | 3 | covered |
| AU | 239 | 0 | sampling_gap |
| KZ | 208 | 1 | covered |
| AT | 192 | 2 | covered |
| TW | 186 | 0 | sampling_gap |
| AE | 167 | 0 | sampling_gap |
| IT | 165 | 4 | covered |
| LT | 159 | 0 | sampling_gap |
| IN | 141 | 1 | covered |
| ES | 130 | 1 | covered |
| IE | 130 | 0 | sampling_gap |
| EE | 128 | 6 | covered |
| LV | 96 | 0 | sampling_gap |
| CZ | 87 | 0 | sampling_gap |
| BR | 87 | 2 | covered |
| CY | 73 | 0 | sampling_gap |
| BG | 72 | 0 | sampling_gap |
| CR | 60 | 0 | sampling_gap |
| MD | 58 | 0 | sampling_gap |
| RO | 49 | 0 | sampling_gap |
| IL | 48 | 0 | sampling_gap |
| BZ | 47 | 0 | sampling_gap |
| ZA | 39 | 0 | sampling_gap |
| DK | 32 | 0 | sampling_gap |
| TH | 29 | 1 | covered |
| ID | 27 | 0 | sampling_gap |
| MY | 26 | 0 | sampling_gap |
| UA | 25 | 0 | sampling_gap |
| LU | 25 | 0 | sampling_gap |
| AL | 25 | 1 | covered |
| BE | 24 | 0 | sampling_gap |
| OM | 24 | 0 | sampling_gap |
| GR | 23 | 0 | sampling_gap |
| MO | 21 | 0 | sampling_gap |
| NO | 21 | 0 | sampling_gap |
| RS | 20 | 0 | sampling_gap |
| MX | 19 | 0 | sampling_gap |
| HU | 18 | 0 | sampling_gap |
| NG | 18 | 0 | sampling_gap |
| BY | 17 | 1 | covered |

### Sampling gaps: 93 countries with supply but 0 verified

| country | supply |
|---|---:|
| IR | 1,383 |
| RU | 889 |
| TR | 459 |
| CN | 338 |
| SC | 327 |
| AU | 239 |
| TW | 186 |
| AE | 167 |
| LT | 159 |
| IE | 130 |
| LV | 96 |
| CZ | 87 |
| CY | 73 |
| BG | 72 |
| CR | 60 |
| MD | 58 |
| RO | 49 |
| IL | 48 |
| BZ | 47 |
| ZA | 39 |
| DK | 32 |
| ID | 27 |
| MY | 26 |
| LU | 25 |
| UA | 25 |
| BE | 24 |
| OM | 24 |
| GR | 23 |
| NO | 21 |
| MO | 21 |
| RS | 20 |
| MX | 19 |
| HU | 18 |
| NG | 18 |
| AM | 15 |
| HR | 15 |
| SK | 15 |
| SI | 10 |
| IQ | 10 |
| IM | 10 |
| PH | 10 |
| CL | 9 |
| TO | 9 |
| NZ | 9 |
| AZ | 8 |
| SA | 8 |
| IS | 7 |
| DO | 7 |
| EG | 7 |
| GL | 6 |
| PK | 6 |
| BA | 6 |
| PT | 5 |
| AR | 5 |
| GE | 4 |
| MN | 4 |
| CO | 4 |
| UZ | 4 |
| MA | 4 |
| PA | 4 |
| MT | 3 |
| PR | 3 |
| KE | 3 |
| KW | 3 |
| KG | 3 |
| KH | 3 |
| DZ | 3 |
| MK | 3 |
| NE | 3 |
| UM | 3 |
| JO | 2 |
| SY | 2 |
| VG | 2 |
| EC | 2 |
| GI | 2 |
| TG | 2 |
| GT | 2 |
| BH | 2 |
| PE | 2 |
| TJ | 1 |

## MENA / Gulf focus

| country | supply | verified | gap |
|---|---:|---:|---|
| AE | 167 | 0 | sampling_gap |
| SA | 8 | 0 | sampling_gap |
| EG | 7 | 0 | sampling_gap |
| KW | 3 | 0 | sampling_gap |
| OM | 24 | 0 | sampling_gap |
| BH | 2 | 0 | sampling_gap |
| JO | 2 | 0 | sampling_gap |
| IQ | 10 | 0 | sampling_gap |
| MA | 4 | 0 | sampling_gap |
| DZ | 3 | 0 | sampling_gap |
| TR | 459 | 0 | sampling_gap |
| IR | 1,383 | 0 | sampling_gap |

> Claimed country comes from the remark/source path. It is a prior, not proof.
> `XX` = no usable claim; it needs server-IP GeoIP or active exit-IP checks.

## Source yield

> `unique new` is marginal in `sources.txt` order; it measures overlap, not absolute quality.

| source | raw | parseable | unique new | countries |
|---|---:|---:|---:|---:|
| `https://raw.githubusercontent.com/Leon406/SubCrawler/main/sub/share/vless` | 41,894 | 41,894 | 20,892 | 0 |
| `https://raw.githubusercontent.com/shabane/kamaji/master/hub/merged.txt` | 35,621 | 34,000 | 14,743 | 92 |
| `https://raw.githubusercontent.com/Argh94/V2RayAutoConfig/main/configs/Vless.txt` | 14,808 | 14,806 | 11,069 | 81 |
| `https://raw.githubusercontent.com/Argh94/V2RayAutoConfig/main/configs/Vmess.txt` | 15,154 | 15,078 | 9,643 | 66 |
| `https://raw.githubusercontent.com/barry-far/V2ray-Config/main/All_Configs_Sub.txt` | 8,850 | 8,780 | 5,816 | 34 |
| `ent.com/DukeMehdi/FreeList-V2ray-Configs/refs/heads/main/Configs/All-DukeMehdi-Configs.txt` | 6,118 | 6,075 | 4,742 | 47 |
| `https://raw.githubusercontent.com/0xRadikal/Free-v2ray-Configs/main/all/configs.txt` | 10,481 | 10,442 | 4,453 | 71 |
| `raw.githubusercontent.com/MatinGhanbari/v2ray-configs/main/subscriptions/v2ray/all_sub.txt` | 3,999 | 3,972 | 3,835 | 52 |
| `https://raw.githubusercontent.com/mahdibland/V2RayAggregator/master/sub/sub_merge.txt` | 4,502 | 4,442 | 3,311 | 72 |
| `https://raw.githubusercontent.com/Argh94/V2RayAutoConfig/main/configs/Trojan.txt` | 4,586 | 4,583 | 3,203 | 53 |
| `https://raw.githubusercontent.com/LalatinaHub/Mineral/master/result/nodes` | 18,597 | 18,584 | 1,105 | 100 |
| `https://raw.githubusercontent.com/Alirewa/V2ray-Configs/main/config.txt` | 2,000 | 1,776 | 1,037 | 37 |
| `https://raw.githubusercontent.com/10ium/V2Hub3/main/merged_base64` | 3,926 | 3,924 | 530 | 50 |
| `https://raw.githubusercontent.com/Surfboardv2ray/Proxy-sorter/main/submerge/converted.txt` | 7,536 | 7,514 | 388 | 70 |
| `https://raw.githubusercontent.com/MhdiTaheri/V2rayCollector/main/sub/mix` | 1,982 | 1,721 | 286 | 23 |
| `https://raw.githubusercontent.com/ts-sf/fly/main/v2` | 402 | 402 | 201 | 3 |
| `https://raw.githubusercontent.com/Argh94/V2RayAutoConfig/main/configs/Hysteria2.txt` | 332 | 329 | 196 | 9 |
| `https://raw.githubusercontent.com/geek-spot/Free-Config/main/all` | 158 | 158 | 134 | 25 |
| `https://raw.githubusercontent.com/ermaozi/get_subscribe/main/subscribe/v2ray.txt` | 369 | 365 | 122 | 35 |
| `https://t.me/s/SOSkeyNET` | 181 | 179 | 101 | 26 |
| `https://raw.githubusercontent.com/Danialsamadi/v2go/main/AllConfigsSub.txt` | 591 | 591 | 85 | 47 |
| `https://t.me/s/v2ray_Extractor` | 206 | 205 | 67 | 0 |
| `https://raw.githubusercontent.com/Mosifree/-FREE2CONFIG/main/Reality` | 209 | 209 | 67 | 0 |
| `ps://raw.githubusercontent.com/mahdibland/V2RayAggregator/master/sub/airport_sub_merge.txt` | 61 | 61 | 60 | 1 |
| `https://t.me/s/v2ray_configs_pools` | 125 | 113 | 59 | 13 |

### Zero-yield sources

- `https://raw.githubusercontent.com/peasoft/NoMoreWalls/master/list_raw.txt` (status 200, raw 310)
- `https://raw.githubusercontent.com/vorz1k/v2box/main/supreme_vpns_2.txt` (status 200, raw 6)
- `https://raw.githubusercontent.com/Danialsamadi/v2go/main/Sub1.txt` (status 200, raw 500)
- `https://raw.githubusercontent.com/Danialsamadi/v2go/main/Sub2.txt` (status 200, raw 91)
- `https://raw.githubusercontent.com/Delta-Kronecker/V2ray-Config/refs/heads/main/config/all_configs.txt` (status 404, raw 0)
- `https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Splitted-By-Protocol/trojan.txt` (status 200, raw 301)
- `https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Splitted-By-Protocol/ss.txt` (status 200, raw 2181)
- `https://raw.githubusercontent.com/Danialsamadi/v2go/main/Splitted-By-Country/AE.txt` (status 200, raw 7)
- `https://raw.githubusercontent.com/SoliSpirit/v2ray-configs/main/Countries/Egypt.txt` (status 404, raw 0)
- `https://raw.githubusercontent.com/MhdiTaheri/V2rayCollector_Py/main/sub/Mix/mix.txt` (status 200, raw 406)
- `https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Splitted-By-Protocol/vless.txt` (status 200, raw 5546)
- `https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Splitted-By-Protocol/vmess.txt` (status 200, raw 764)
- `https://raw.githubusercontent.com/chengaopan/AutoMergePublicNodes/master/list.txt` (status 200, raw 620)
- `https://raw.githubusercontent.com/mahsanet/MahsaFreeConfig/main/mci/sub_1.txt` (status 200, raw 60)
- `https://raw.githubusercontent.com/Leon406/SubCrawler/main/sub/share/ss` (status 200, raw 478)
