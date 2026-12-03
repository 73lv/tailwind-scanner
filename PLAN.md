# Build plan — Tailwind (Trading track)

Project name: **Tailwind**. Folder path stays `/workspace/long-tail-scanner` for now.
Data by Coingecko API.

**Deadline:** submit on Superteam Earn before 15 Dec 2026 23:59 UTC (= 16 Dec 00:59 Lagos). Winners 22 Dec.
**Analyst key form deadline:** 12 Dec 23:59 UTC (13 Dec 00:59 Lagos) - claim EARLY (needed for OHLCV, token info, categories, megafilter).

## Judging lens (Trading): "are the numbers right, and is the risk handled?"
Usefulness · CoinGecko data at work · Execution (judge can run from README) · Solana integration · Design + 3-min demo.
Winning angle: transparent score math, risk flags on every row, honest backtest of the signal (no profit claims needed), paper-trade log.

## Architecture
CoinGecko onchain REST -> `client.py` (key/keyless, rate limit, retry) -> `collect.py` (trending 5m/1h/6h/24h + new pools + top pools, dedupe per token)
-> `scoring.py` (7 sub-scores + risk penalties + stage) -> `narratives.py` (themes + dynamic clusters + narrative score + delta vs last scan)
-> outputs: CLI table, JSON, Markdown, **web dashboard (to build)**, snapshot store (jsonl -> SQLite).

## Stack
Python 3 stdlib core (done) · FastAPI (or plain http.server) JSON API · Next.js/Vite + Tailwind CSS single-page dashboard (Vercel/Render deploy) ·
SQLite for snapshots + paper trades · optional LLM summary via any API. API key stays server-side (`.env`, never committed).

## Differentiators beyond the recipe (avoid "recipe with a new skin")
1. Narrative layer (grouping + velocity across scans) - the core idea.
2. Signal backtester: replay stored snapshots + pool OHLCV (Analyst) to measure hit rate / drawdown of EARLY signals, incl. dead pools.
3. Paper-trade ledger with entry at signal, exit rules (TP/SL/time), PnL and max drawdown - risk visible.
4. Solana: wallet connect (Phantom) + Jupiter quote deep link for paper entry; holder concentration via top_holders (Analyst).

## Schedule (today = 3 Dec)
| Date | Goal |
|---|---|
| 3 Dec | MVP CLI done. **Analyst key set.** |
| 4 Dec | **DONE 3 Dec:** key verified on pro host (500 rpm); token info, top-holders concentration flags, category momentum + discovery added. |
| 5 Dec | **DONE 3 Dec:** SQLite store + 5-min watcher running in background; velocity vs 30 min ago. |
| 6-7 Dec | Pool OHLCV sparklines + stage refinement; calibrate weights against stored data. |
| 8-9 Dec | **DONE 3 Dec:** web dashboard (narrative cards with velocity, category momentum, signal table, token drawer with OHLCV candles, attribution footer). |
| 10 Dec | **DONE 3 Dec:** paper-trade ledger + read-only Jupiter quote and link. Wallet connect skipped on purpose (no signing). |
| 11 Dec | **DONE 3 Dec:** backtester over stored signals + CoinGecko 1m OHLCV; dashboard + CLI; 1% cost assumption shown; small samples labelled. |
| 12 Dec | **DONE 3 Dec:** plain-language summary per signal/narrative from deterministic templates (no LLM). Live demo deploy still open. (Key form deadline 12 Dec 23:59 UTC.) |
| 13 Dec | Polish, README (setup, .env.example, API-use + Solana-use sections, 2-4 screenshots), build-in-public posts tagging @coingecko_api @superteam. |
| 14 Dec | Record <=3 min demo video (script: docs/DEMO_SCRIPT.md); secrets scan of repo; dry run from clean clone. |
| 15 Dec | Submit by early afternoon (buffer before 23:59 UTC). Needs: repo URL, video, live link, project name (Tailwind), CoinGecko-API role, Solana usage, X handles. |

**Added 3 Dec (requested by Adam):** per-token THESIS + NARRATIVE (narrative context, bull/bear, confirm/invalidate, conviction) in the drawer, signals table, `--explain`, MD report and JSON.
