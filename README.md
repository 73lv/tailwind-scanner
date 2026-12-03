# Tailwind

**Tailwind** is a Solana memecoin **early-narrative scanner** for the CoinGecko API x Superteam *Long Tail* hackathon (Trading track).
It pulls trending / new / top Solana pools from CoinGecko's onchain (GeckoTerminal) endpoints, scores each token's
momentum with a transparent 0-100 signal score, groups tokens into **narratives** (AI, dogs, politics, stocks...), and
ranks both, so you can spot a theme gaining steam *before* it peaks. Risk is always visible: every signal carries flags
(low liquidity, bot-like flow, overextended, dumping...). Paper-trade first.

> Data by Coingecko API.

## Quick start
```bash
export COINGECKO_API_KEY=...   # hackathon Analyst key (env only - never put the real key in a file in the repo)
export COINGECKO_PLAN=pro      # pro (default: auto-detect) | demo; omit the key to run keyless with reduced coverage
python3 scan.py                # Python 3.10+, no dependencies
python3 scan.py --top 20 --json out.json --md report.md
python3 scan.py --watch 300    # scan every 5 min, store history in SQLite (data/tailwind.db)
python3 scan.py --history AI   # stored score/volume history of narratives matching "AI"
scripts/watch_start.sh         # background watcher (log: data/watch.log, pid: data/watch.pid)
scripts/watch_stop.sh
python3 tests/test_scoring.py && python3 tests/test_enrich_store.py
```
(`.env.example` shows the variable names; a local `.env` is gitignored.)

## How CoinGecko API is used
| Endpoint (`/onchain/...`) | Use in Tailwind | Plan |
|---|---|---|
| `networks/solana/trending_pools?duration=5m/1h/6h/24h` | attention / momentum candidates | all* |
| `networks/solana/new_pools` (pages 1-2) | freshly launched pools | all* |
| `networks/solana/pools?sort=h24_volume_usd_desc` | baseline of active pools | all* |
| `categories` | category momentum (1h/6h volume change) + discovery of extra pools | Analyst+ |
| `categories/{id}/pools` | Solana pools in the hottest categories (narrative-driven discovery) | Analyst+ |
| `networks/solana/tokens/{addr}/info` | GT score, mint/freeze authority, honeypot, dev holding, CoinGecko categories, holder distribution | Analyst+ |
| `networks/solana/tokens/{addr}/top_holders` | holder concentration excluding LP wallets (HOLDER_CONC / WHALE flags) | Analyst+ |
| `.../pools/{addr}/ohlcv/{timeframe}` | planned: sparklines + backtest | Analyst+ |

\*Keyless access on `api.coingecko.com` is partial; without a key the client falls back to the public GeckoTerminal API
(also operated by CoinGecko) and reports which source served each call. With a key it never falls back; each scan prints
`All calls served by CoinGecko API: YES`. Pro/Analyst keys use `pro-api.coingecko.com` + `x-cg-pro-api-key`, Demo keys `api.coingecko.com` + `x-cg-demo-api-key`.
Enrichment results are cached in SQLite (60 min; 10 min when holder data is not indexed yet) to stay call-efficient.

## How Solana is used
All data is Solana onchain DEX data (Raydium, Orca, Meteora, Pump.fun-launched pools...) via CoinGecko's `solana` network id.
Planned: Solana wallet connect + Jupiter quote link for one-click *paper* entries and a paper-trade ledger.

## Signal score (0-100)
Weights: volume acceleration 25 · txn growth 15 · buy pressure 15 · liquidity quality 15 · participation 10 · age sweet-spot 10 · price trend 10, minus risk penalties.
Acceleration compares $/hr run-rates (15m vs 1h, 1h vs 6h, 6h vs 24h) using the *effective* window = min(window, pool age).
Stages: `EARLY` (young, accelerating, buyers in control) · `BUILDING` · `EXTENDED` (already ran) · `FADING` · `REVIVAL` (old pool re-igniting) · `MATURE`.
Narrative score = 50% quality of top-3 members + breadth + group volume acceleration + share of members still early.

## History and velocity
Every scan is stored in SQLite (`scans`, `signals`, `narratives`, `categories`, `token_cache`). Narratives and tokens are compared with the scan
closest to 30 minutes earlier: score change, member count change and volume change, labelled `RISING` / `STEADY` / `COOLING` / `NEW`.
Velocity is only shown when real history exists - it is never estimated.

## Risk flags
LOW_LIQ, THIN_LIQ, SELL_PRESSURE, BOT_LIKE, DUMPING, OVEREXTENDED, BRAND_NEW, FDV>>LIQ, FEW_TRADERS, LOW_ACTIVITY, OLD_POOL (from pool data) and
HONEYPOT, MINT_AUTH, FREEZE_AUTH, HOLDER_CONC (top-10 non-LP holders >40%), HOLDERS_TOP10>25%, WHALE>10%, DEV_HOLD>10%, LOW_GT_SCORE (from token info / holders).
Unknown holder data (very new tokens) is shown as `-` and never penalised.

## Files
`scan.py` CLI · `scanner/client.py` API client · `scanner/collect.py` fetch+normalise · `scanner/scoring.py` signal score ·
`scanner/narratives.py` grouping · `scanner/enrich.py` token info + holders risk · `scanner/categories.py` category momentum ·
`scanner/store.py` SQLite history/velocity · `scripts/` watcher start/stop · `tests/` · `samples/` real output · `PLAN.md` build plan.

The Python package stays `scanner` (internal module). The repo folder is still `long-tail-scanner` for now.

## Limits / honesty
Scores are heuristics, not predictions; no profit claims. Names on Pump.fun are noisy, so dynamic clusters can be junk. Do not commit `.env`.
Built during the hackathon window (from 1 Dec 2026).

Data by Coingecko API.
