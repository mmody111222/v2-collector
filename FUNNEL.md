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
- **Unclaimed configs get a measured share** (`EXPLORE=0.15`). They are 58% of
  supply and the only route to a country that publishes no claims. Their exit
  country is recorded, so the next run can allocate them for real.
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
