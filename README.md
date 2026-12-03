# Tailwind

**Tailwind** is a Solana memecoin **early-narrative scanner** built for the CoinGecko API x Superteam *Long Tail* hackathon (Trading track).
It watches CoinGecko's onchain data for Solana, scores every token with a transparent 0-100 signal, groups tokens into **narratives**
(AI, animal meta, politics, tokenized stocks, CoinGecko categories...), and shows which themes are *accelerating* compared with 30 minutes ago, so a
trader can spot a narrative **before it peaks**. Risk is never hidden: each signal carries flags (thin liquidity, bot-like flow, holder
concentration, mint/freeze authority, already overextended...). Built for paper trading first.

> **Data by Coingecko API.** Not financial advice. Paper trade first.

![Tailwind overview](docs/screenshots/01-overview.png)

| Narratives, category momentum and ranked signals | Token detail: pool OHLCV candles, score history, holder risk |
|---|---|
| ![signals](docs/screenshots/02-signals-risk-flags.png) | ![token detail](docs/screenshots/03-token-detail.png) |

## What it does
1. **Collects** Solana pools: trending (5m/1h/6h/24h), new pools, top by volume, plus pools from the hottest CoinGecko onchain *categories*.
2. **Scores** each token: volume acceleration, txn growth, buy pressure, liquidity quality, participation, age and price trend, minus risk penalties.
3. **Enriches** the top candidates (Analyst plan) with token info and top holders: GeckoTerminal score, mint/freeze authority, honeypot, dev holding,
   holder concentration (excluding LP wallets) and CoinGecko categories.
4. **Groups** tokens into narratives (curated themes, CoinGecko categories, and shared-word clusters) and scores each narrative.
5. **Remembers** every scan in SQLite, so narratives and tokens get **velocity**: score / volume / member change vs ~30 min ago (`RISING`, `STEADY`, `COOLING`, `NEW`). Velocity only appears when real history exists.
6. **Shows** it all in a local dashboard that auto-refreshes, with per-token 5-minute candles from CoinGecko pool OHLCV.

## Setup
Python 3.10+, **no dependencies** (stdlib only). Optional: Chrome/Chromium to regenerate screenshots.
```bash
git clone https://github.com/73lv/tailwind-scanner && cd tailwind-scanner
export COINGECKO_API_KEY=...      # your key; read from the environment only. Never commit it.
export COINGECKO_PLAN=pro         # pro (Analyst/paid key) | demo | auto (default: probes the pro host first)
python3 scan.py                   # one scan, prints narratives + signals
python3 scan.py --watch 300       # scan every 5 min and store history in data/tailwind.db
python3 dashboard.py              # http://127.0.0.1:8787  (reads data/tailwind.db)
```
Helpers: `scripts/watch_start.sh` / `watch_stop.sh` (background watcher, log `data/watch.log`), `scripts/dashboard_start.sh` / `dashboard_stop.sh`.
`.env.example` lists the variable names; a local `.env` is gitignored. Without a key it runs keyless with reduced coverage (see below).
Other commands: `python3 scan.py --top 20 --json out.json --md report.md`, `python3 scan.py --history AI` (stored narrative history).

Tests: `python3 tests/test_scoring.py && python3 tests/test_enrich_store.py && python3 tests/test_dashboard.py`

## How CoinGecko API is used
CoinGecko data is the product: every number on screen comes from these endpoints (base `https://pro-api.coingecko.com/api/v3/onchain`, header `x-cg-pro-api-key`).
| Endpoint | Use in Tailwind | Plan |
|---|---|---|
| `networks/solana/trending_pools?duration=5m/1h/6h/24h` | attention / momentum candidates | all* |
| `networks/solana/new_pools` | freshly launched pools | all* |
| `networks/solana/pools?sort=h24_volume_usd_desc` | baseline of active pools | all* |
| `categories` | category momentum (1h / 6h volume change) shown in the dashboard and used for discovery | Analyst+ |
| `categories/{id}/pools` | Solana pools in the hottest categories (narrative-driven discovery) | Analyst+ |
| `networks/solana/tokens/{addr}/info` | GT score, mint/freeze authority, honeypot, dev holding, categories, holders | Analyst+ |
| `networks/solana/tokens/{addr}/top_holders` | holder concentration excluding LP wallets | Analyst+ |
| `networks/solana/pools/{addr}/ohlcv/minute` | 5-minute candles for the token detail chart | Analyst+ |
| `/key` | plan and credit usage at watcher start | all |

\*Keyless access on `api.coingecko.com` is partial. Without a key the client falls back to the public GeckoTerminal API (also operated by CoinGecko)
and records which source served each call. With a key there is no fallback, and each scan prints `All calls served by CoinGecko API: YES`.
Enrichment is cached in SQLite (60 min; 10 min while holder data is not indexed) and the watcher uses roughly 15-40 calls per 5-minute scan, far below 500 requests/min.
The API key stays server-side: the dashboard proxies OHLCV and never sends the key to the browser.

## How Solana is used
All data is Solana onchain DEX data (network id `solana`: Raydium, Orca, Meteora, Pump.fun-launched pools and more): pools, token authorities,
holders and OHLCV. Tailwind judges Solana-specific risks directly: mint and freeze authority, LP wallets vs real holders, Pump.fun launch graduation,
very new pools. Planned next: wallet connect plus a Jupiter quote link for one-click *paper* entries and a paper-trade ledger.

## Signal score (0-100)
Weights: volume acceleration 25 · txn growth 15 · buy pressure 15 · liquidity quality 15 · participation 10 · age sweet-spot 10 · price trend 10, minus risk penalties.
Acceleration compares $/hr run-rates (15m vs 1h, 1h vs 6h, 6h vs 24h) over the window the pool has actually lived (min(window, pool age)).
Stages: `EARLY` young + accelerating + buyers in control · `BUILDING` · `EXTENDED` already ran · `FADING` · `REVIVAL` old pool re-igniting · `MATURE`.
Narrative score = 50% quality of its top-3 tokens + breadth + group volume acceleration + share of members still early.

## Risk flags
Pool data: LOW_LIQ, THIN_LIQ, SELL_PRESSURE, BOT_LIKE, DUMPING, OVEREXTENDED, BRAND_NEW, FDV>>LIQ, FEW_TRADERS, LOW_ACTIVITY, OLD_POOL.
Token info / holders: HONEYPOT, MINT_AUTH, FREEZE_AUTH, HOLDER_CONC (top-10 non-LP holders >40%), HOLDERS_TOP10>25%, WHALE>10%, DEV_HOLD>10%, LOW_GT_SCORE.
Unknown holder data (very new tokens, or supply not yet known) is shown as `-` and never penalised.

## Layout
`scan.py` CLI + watcher · `dashboard.py` + `dashboard/index.html` web UI · `scanner/` (`client.py` API, `collect.py`, `scoring.py`, `narratives.py`, `enrich.py`,
`categories.py`, `store.py` SQLite history, `dashboard_data.py`) · `tests/` · `samples/` real output · `docs/screenshots/` · `PLAN.md` build plan.

## Limits and honesty
Scores are heuristics, not predictions, and no profit is claimed. Pump.fun names are noisy, so some word clusters are junk. CoinGecko category ids
span all networks, so only Solana pools are kept. Built during the hackathon window (from 1 Dec 2026).

Data by Coingecko API.
