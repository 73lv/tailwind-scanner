# Tailwind - 3-minute demo script

Target length: 2:50 to 3:00. Screen: the dashboard at http://127.0.0.1:8787 with the watcher running (`scripts/watch_start.sh`, `scripts/dashboard_start.sh`).
Before recording: let the watcher run for at least 1-2 hours so velocity and the backtest have real history. Run `python3 scan.py --backtest` once.
Use a token that is in the table at recording time; do not script a specific coin.

| Time | Screen | Voice-over |
|---|---|---|
| 0:00-0:15 | README title, then the dashboard header | "This is Tailwind, a Solana memecoin early-narrative scanner built on the CoinGecko API. Memecoins move in narratives, like AI, animal meta, politics. Tailwind tries to show which narrative is accelerating before it peaks, and is honest about the risk." |
| 0:15-0:40 | Narrative cards; hover RISING / NEW badges; point to the "In plain words" line | "Every 5 minutes Tailwind pulls Solana trending pools, new pools, top pools and the hottest CoinGecko categories. It groups tokens into narratives and compares each one with 30 minutes ago: rising, steady or cooling. Each card has a plain-language summary built only from these numbers. No LLM, nothing invented." |
| 0:40-0:55 | Category momentum panel | "This panel is CoinGecko's onchain categories endpoint: 1-hour and 6-hour volume change by category, which also drives discovery of new pools." |
| 0:55-1:20 | Signals table; hover a row tooltip; point to risk flag chips | "Every token gets a transparent 0-100 score: volume acceleration, transaction growth, buy pressure, liquidity, participation, age and trend, minus risk penalties. The stage says whether it is early, building or already extended. Risk is never hidden: thin liquidity, bot-like flow, holder concentration, mint or freeze authority." |
| 1:20-1:50 | Click a token; drawer opens: Thesis (what it is, narrative and siblings, bull and bear case, confirm / invalidate, conviction), then candles, score history, holders | "Clicking a token opens its thesis: what it is, which narrative it sits in and how that narrative is moving, the bull case, the risks, and exactly what would confirm or invalidate it, all built from real fields. Then 5-minute candles from CoinGecko pool OHLCV, its score history from our SQLite store, and token info plus top holders: GeckoTerminal score, authorities, honeypot check, top-10 holder share excluding LP wallets." |
| 1:50-2:15 | Paper panel in the drawer: set $50, TP/SL, show the live Jupiter quote and link; click Paper enter | "Tailwind is paper-trade first. Here is a live, read-only Jupiter quote for 50 dollars of SOL into this token: expected output, price impact and route. I open a paper position with take-profit, stop-loss and max hold. No wallet and no signing. The jup.ag link is there if you want to look yourself." |
| 2:15-2:30 | Scroll to the ledger | "The ledger marks every position to market each scan with CoinGecko token prices, closes it at take-profit, stop-loss or max hold, and counts a 1% cost." |
| 2:30-2:52 | Backtest section; point to the n column and the "small sample" labels | "Does the score mean anything? The backtester takes every first crossing of a score threshold, fetches CoinGecko 1-minute candles and measures what happened 15 minutes, 1 hour and 4 hours later, net of costs, with drawdown and rugs counted as minus 100%. Read the sample size: this is [n] events from [hours] of history, so it is a sanity check, not proof of an edge." (Read the real numbers from the screen; do not round them up.) |
| 2:52-3:00 | Footer: "Data by Coingecko API. Not financial advice. Paper trade first." Then the repo URL | "Data by CoinGecko API. Open source at github.com/73lv/tailwind-scanner. Paper trade first." |

## Recording tips
- 1080p, browser zoom 90-100%, hide bookmarks and any other tabs. Never show a terminal with environment variables or the key.
- If a quote fails on screen (illiquid token), pick another token. Do not edit numbers.
- Keep claims to what the screen shows: no profit claims.
