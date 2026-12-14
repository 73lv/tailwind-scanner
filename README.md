# Tailwind

**Tailwind is a Solana memecoin scanner that finds early coins by market-cap tier, filters out junk, and tells you the story behind each coin using real X posts.**

Built for the **Long Tail hackathon (CoinGecko API x Superteam)**, Trading & Financial Markets track.

Solana launches thousands of memecoins a day. Most are rugs, bundles or copies, and the few that matter usually start moving while they are still tiny. Tailwind scans Solana pools through the CoinGecko API every few minutes, sorts coins into three market-cap tiers (starting at $2K), cuts the junk with a safety filter, and writes a short lore line for each coin that quotes the X post the story comes from. The same signals go to Telegram as DM alerts and group calls.

- **Live site:** https://tailwind-scanner.onrender.com
- **Telegram bot:** [@Tailwinddbot](https://t.me/Tailwinddbot)
- **Add the bot to a group:** https://t.me/Tailwinddbot?startgroup=calls
- **Source:** https://github.com/73lv/tailwind-scanner

> Powered by CoinGecko API. Not financial advice. Scores are transparent rules over public data, not predictions.

## How it works

1. **Collect.** Each full scan reads Solana pools from CoinGecko onchain data: trending pools (5m, 1h, 6h, 24h, plus page 2 for 1h/6h/24h), new pools, top pools by 24h volume, and pools from the hottest CoinGecko onchain categories. Between full scans a lightweight **fast lane** (default every 120 s) checks new pools and adds in-tier coins with enough liquidity and more buys than sells right away.
2. **Score.** Every coin gets a 0-100 signal score from volume acceleration, transaction growth, buy pressure, liquidity quality, participation, pool age and price trend, minus risk penalties. Each coin also gets a stage (Early, Building, Extended, Fading, Revival, Mature).
3. **Enrich and check safety.** Token info and top holders from CoinGecko, plus RugCheck's public report, feed the junk filter (see [Safety filter](#safety-filter-safety_v2)).
4. **Sort into tiers.** Coins are placed in Low, Average or Higher by market cap (FDV when market cap is missing). Coins outside $2K-$500K are dropped.
5. **Find the story on X.** Posts from a curated X watchlist, X-search results pushed to Tailwind, and the post a coin's own X link cites are matched to coins. The lore is written only from those posts (see [Lore](#lore-built-only-from-x-posts)).
6. **Watch X for contract-address calls.** Contract addresses found in X posts can be pushed to Tailwind as candidates. Tailwind looks them up on CoinGecko and adds the ones that pass the same tier and safety rules.
7. **Show and alert.** The dashboard lists the coins by tier. Telegram DM subscribers get alerts, and groups that added the bot get calls, both with the source-first lore.

```
CoinGecko onchain API ──► collect / fast lane ──► score ──► enrich + SAFETY_V2 junk filter ──► tier sort
                                                                      │
X posts (watchlist, X-search candidates, ingest) ──► match to coins ──► lore (X posts only)
                                                                      │
                                              dashboard  ·  Telegram DM alerts  ·  Telegram group calls
```

## Market-cap tiers

| Tier | Market cap | Liquidity floor (junk below) |
|---|---|---|
| **Low** (default view) | $2K - $20K | $3K |
| **Average** | $20K - $150K | $7K |
| **Higher** | $150K - $500K | $25K |

- Market cap comes from CoinGecko's `market_cap_usd`; when a fresh pool has none yet, FDV is used and labelled "FDV". A coin with no cap data is kept and counts as Low.
- At a shared boundary the higher tier wins: $20K is Average and $150K is Higher. Coins under $2K or over $500K are excluded.
- The Average floor of $7K is set on the live deployment with `JUNK_MIN_LIQ_AVG`. The code default for that floor is $10K.
- Tier overrides: `LOW_CAP_MIN` / `LOW_CAP_MAX`, `AVG_CAP_MIN` / `AVG_CAP_MAX`, `HIGH_CAP_MIN` / `HIGH_CAP_MAX`. Floor overrides: `JUNK_MIN_LIQ` (Low), `JUNK_MIN_LIQ_AVG`, `JUNK_MIN_LIQ_HIGH`.

The page has a Low / Average / Higher switch, the chips **All**, **Hot now**, **New** and **Watchlist**, a themes dropdown, and a "Show all (N hidden)" toggle that reveals coins the junk filter hid.

## Safety filter (SAFETY_V2)

A coin is marked junk, and hidden from the default list and from alerts, when the data already collected shows a hard fault. Missing data is never junk by itself.

**Base checks**
- liquidity under the tier's floor
- bundled wallets or a high insider share on RugCheck
- mint or freeze authority not revoked
- top 10 holders too concentrated
- tracked smart wallets sold out: more tracked wallets sold 80%+ of their position than still hold it
- no clear story (fast-lane and X-search finds are still shown before a story is written)

**P0 hard cuts (`SAFETY_V2`, on by default)**
- the dev has rugged before, or has 3+ earlier launches that never got past $15K
- risky Token-2022 extensions
- dev holds more than 15%
- liquidity not locked (bonding-curve launchpads such as pump.fun are exempt)
- top 10 holders above 40% (Low), 35% (Average) or 30% (Higher), excluding pools, LP and locker accounts
- wash trading: more than 10 transactions per trader in the last hour
- holders leaving while volume spikes
- liquidity larger than 1.5x market cap
- dumping: down 30% or more in the last hour
- old pool
- a copy (vamp) of an earlier coin

Junk coins stay visible behind "Show all".

## Lore: built only from X posts

The lore for each coin is built only from X: posts the X watchlist feed ingests for the coin, X-search candidate posts, and the post the coin's own X link cites. Website text, token-page descriptions, news and CoinGecko categories are not inputs. No LLM is used and nothing is invented.

**Source-first format** (lowercase):
```
from an x post by @handle: "<short exact quote>"
there's signs of real buying, X buys vs Y sells in the last hour.
```
- The buys-vs-sells line appears only when buys are at least 1.15x sells in the last hour.
- A written thesis can be pushed to `POST /api/xwatch/ingest` (optional `theses` array, authenticated with the ingest token). It takes priority over the template for 24 hours (`THESIS_TTL_H`). Placeholder lines are rejected.
- When there is no written thesis, the template uses the buying line if it applies, otherwise quotes a real non-promo X post tied to the coin. Promo posts and posts from the coin's own account are never quoted.
- With no usable X post, the coin shows `no clear story on x yet, it's just trading on momentum.`
- `GET /api/xwatch/thesis-queue` lists the non-junk coins a writer should cover.

**On Telegram calls and DM alerts** the lore leads with the source:
```
Lore: From an X post by @handle: "<short exact quote>"
X: post by @handle (<post_url>)
```

## Narrative themes

Each coin gets one primary theme from its name and symbol and its CoinGecko categories: **Tech / AI**, **Viral**, **Animal**, **Politics / Celebrity**, **Finance / DeFi** or **Gaming**, or **Other / Unthemed**. The themes strip at the top of the page shows which theme is heating up.

## Telegram

One bot, [@Tailwinddbot](https://t.me/Tailwinddbot), serves both DM alerts and group calls. Telegram allows only one update consumer per bot token, so `scanner/tgingress.py` receives every update through one webhook and routes private chats to the DM bot and groups to the calls bot.

**DM alerts**
1. Open [@Tailwinddbot](https://t.me/Tailwinddbot) and send `/start`. You can also press **Alerts** on the site to connect with your chosen tiers.
2. `/tiers` picks which market-cap tiers you get alerts for. `/status` shows your settings.
3. Other DM commands: `/themes`, `/minconviction`, `/pause`, `/resume`, `/stop`.

DM alerts are evaluated when a coin crosses `ALERTS_MIN_SCORE` (default 30), and each subscriber only gets alerts that match their tiers, themes and minimum conviction.

**Group calls**
1. Add the bot with [this link](https://t.me/Tailwinddbot?startgroup=calls), or add @Tailwinddbot to the group and send `/start@Tailwinddbot`.
2. `/tier low` limits calls to the Low tier (`/tier average`, `/tier higher`, `/tier all` also work).
3. `/stop` unsubscribes the group, `/help` lists the commands.

A group call is posted for a coin that is in the Low tier ($2K-$20K, liquidity at least $3K), caught early (pool under 6 hours old and not already run), not junk, and has a scanner score of at least `CALLS_MIN_SCORE` (default 30). Each coin is announced once per chat.

Both DM alerts and group calls carry the source-first `Lore:` and `X:` lines.

## How CoinGecko API is used

All market data comes from CoinGecko's onchain (GeckoTerminal) API, base `https://pro-api.coingecko.com/api/v3/onchain` with a Pro key.

| Endpoint | Use in Tailwind |
|---|---|
| `onchain/networks/solana/trending_pools` | trending candidates for 5m / 1h / 6h / 24h, plus page 2 for 1h / 6h / 24h |
| `onchain/networks/solana/new_pools` | freshly launched pools (full scan and fast lane) |
| `onchain/networks/solana/pools?sort=h24_volume_usd_desc` | active pools by 24h volume |
| `onchain/categories` | ranks onchain categories by recent volume change |
| `onchain/categories/{id}/pools` | Solana pools in the hottest categories |
| `onchain/networks/solana/tokens/{address}/pools` | looks up pools for contract addresses found on X |
| `onchain/networks/solana/tokens/{address}/info` | security data, GT score, categories, holder distribution, logo |
| `onchain/networks/solana/tokens/{address}/top_holders` | holder concentration excluding LP wallets |
| `onchain/networks/solana/tokens/{address}/top_traders` | builds the smart-wallet list from coins that ran |
| `onchain/networks/solana/pools/{address}/ohlcv/minute` | price candles for the coin detail chart |
| `onchain/simple/networks/solana/token_price/{addresses}` | token prices |
| `/api/v3/key` | plan and credit usage |

The API key stays on the server and is never sent to the browser. An API credit guard keeps full scans at least 5 minutes apart and pauses scanning for the rest of the UTC day once `TAILWIND_DAILY_CALL_BUDGET` is used. `GET /healthz` reports state for health checks.

Other public sources, all optional: RugCheck (safety report), Jupiter token search (coin links and holder stats), DexScreener, and the X API for the watchlist.

## Architecture

Python 3, standard library only. One process (`dashboard.py`) serves the web UI and API, runs the scanner in an embedded thread, and handles the Telegram webhook.

| Module | Role |
|---|---|
| `dashboard.py` | HTTP server: dashboard, JSON API, `/healthz`, the X feed ingest endpoint and the shared Telegram webhook |
| `dashboard/index.html` | single-page dashboard (tiers, chips, themes, coin detail) |
| `scan.py` | command-line scanner and watcher |
| `scanner/client.py` | CoinGecko onchain API client that records which source served each call |
| `scanner/collect.py` | collects and normalises candidate Solana pools |
| `scanner/fastlane.py` | 120-second new-pool lane between full scans |
| `scanner/embedded.py` | scan loop inside the web process |
| `scanner/scoring.py` | 0-100 signal score and stages |
| `scanner/enrich.py` | token info and top holders, cached in SQLite |
| `scanner/filter.py` | market-cap tiers, liquidity floors and the junk / SAFETY_V2 filter |
| `scanner/mcap.py` | market cap / FDV helpers |
| `scanner/categories.py`, `scanner/themes.py`, `scanner/narratives.py` | category momentum and the one-theme-per-coin grouping |
| `scanner/xwatch.py` | X watchlist matching, ingest of posts, X-search candidates and written theses |
| `scanner/lore.py`, `scanner/writeup.py` | coin evidence and the X-only lore / thesis text |
| `scanner/loresrc.py` | source-first `Lore:` and `X:` lines for Telegram |
| `scanner/vamp.py` | copy (vamp) and original (OG) detection |
| `scanner/smartwallets.py` | smart-wallet tracking used by the junk filter and ranking |
| `scanner/confirm.py`, `scanner/signals.py` | optional off-chain source checks |
| `scanner/coinstory.py`, `scanner/thesis.py`, `scanner/explain.py`, `scanner/plain.py` | narrative, thesis and plain-English labels for the UI and API |
| `scanner/hints.py` | optional read-only narrative hints feed |
| `scanner/store.py` | SQLite history of scans, used for velocity |
| `scanner/dashboard_data.py` | builds the dashboard API payloads |
| `scanner/guard.py` | API credit budget and per-IP rate limits |
| `scanner/alerts.py` | alert engine (Telegram first; Discord, webhook and X optional) |
| `scanner/subscribers.py` | Telegram DM subscriptions and per-user filters |
| `scanner/callsbot.py` | Telegram group calls |
| `scanner/tgingress.py` | one Telegram update ingress shared by DMs and groups |
| `scanner/jupiter.py` | Jupiter swap links and read-only quotes (never signs anything) |

## Setup

```bash
git clone https://github.com/73lv/tailwind-scanner && cd tailwind-scanner
export COINGECKO_API_KEY=...      # read from the environment only, never commit it
export COINGECKO_PLAN=pro
python3 scan.py                   # one scan
python3 dashboard.py              # http://127.0.0.1:8787
```

Put secrets in a local `.env` (gitignored) or in your host's environment settings. `.env.example` lists the variable names.

### Environment variables (names only)

| Group | Variables |
|---|---|
| CoinGecko | `COINGECKO_API_KEY`, `COINGECKO_PLAN`, `TAILWIND_DAILY_CALL_BUDGET` |
| Web app | `PORT`, `HOST`, `PUBLIC_URL`, `TAILWIND_PUBLIC`, `TAILWIND_EMBEDDED_WATCHER`, `TAILWIND_SCAN_INTERVAL`, `TAILWIND_MIN_INTERVAL`, `TAILWIND_DB`, `TAILWIND_OVERVIEW_CACHE_S` |
| Fast lane | `FAST_SCAN_INTERVAL`, `FAST_SCAN_PAGES` |
| Tiers and floors | `LOW_CAP_MIN`, `LOW_CAP_MAX`, `AVG_CAP_MIN`, `AVG_CAP_MAX`, `HIGH_CAP_MIN`, `HIGH_CAP_MAX`, `JUNK_MIN_LIQ`, `JUNK_MIN_LIQ_AVG`, `JUNK_MIN_LIQ_HIGH`, `SAFETY_V2` |
| X feed and lore | `X_BEARER_TOKEN`, `XWATCH_INGEST_TOKEN`, `XWATCH_CAND_MAX`, `XWATCH_INSTANT`, `THESIS_TTL_H`, `THESIS_KEEP_H`, `LORE_ENABLED`, `LORE_MAX_PER_SCAN`, `LORE_TTL_H` |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_LIVE`, `TELEGRAM_SUBSCRIPTIONS`, `TELEGRAM_WEBHOOK`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_MAX_PER_CHAT_HOUR` |
| Alerts | `ALERTS_ENABLED`, `ALERTS_DRY_RUN`, `ALERTS_MIN_SCORE`, `ALERTS_MIN_CONVICTION`, `ALERTS_COOLDOWN_MIN`, `ALERTS_THEME_COOLDOWN_MIN`, `ALERTS_MAX_PER_HOUR`, `ALERTS_TRIGGERS`, `ALERTS_TIERS`, `ALERTS_DASHBOARD_URL`, `CALLS_MIN_SCORE` |
| Other sources | `RUGCHECK`, `SOURCES_ENABLED`, `SOURCES_MAX_PER_SCAN`, `SOURCES_TOP_N`, `SIGNALS_ENABLED`, `CRYPTOPANIC_TOKEN`, `VAMP_SEARCH`, `NARRATIVE_HINTS_PATH`, `SMART_ENABLED`, `SMART_DISABLE`, `SMART_WALLETS`, `SMART_WALLETS_FILE` |

## Tests

```bash
python3 tests/run_all.py
```

The tests use the standard library only and make no network calls.

## Deploy

The live site runs on Render as one free web service (`render.yaml`): start command `python3 dashboard.py`, health check `/healthz`.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/73lv/tailwind-scanner)

Any container host works with the included `Dockerfile`. On the free plan the SQLite database has no persistent disk, so scan history and Telegram subscriptions reset on a redeploy or restart. After a redeploy, send `/start` to @Tailwinddbot in DM and `/start@Tailwinddbot` in the group again.

## Limits

Scores are heuristics, not predictions, and no profit is claimed. Lore depends on real X posts being found for a coin; when none is found, Tailwind says so instead of guessing. Meme names are noisy, and many coins stay in Other / Unthemed.

_Tailwind is an independent project built on the CoinGecko API and is not an official CoinGecko product._

Data by CoinGecko API.
