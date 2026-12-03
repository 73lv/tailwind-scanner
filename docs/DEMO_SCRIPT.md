# Tailwind - 3-minute demo script

Target length: 2:50 to 3:00. Screen: the dashboard at http://127.0.0.1:8787 with the watcher running (`scripts/watch_start.sh`, `scripts/dashboard_start.sh`).
Before recording: let the watcher run 1-2 hours so velocity and the backtest have real history, and run `python3 scan.py --backtest` once. Use a coin that is on screen at recording time; do not script a specific coin.
Deep links let you cut between scenes: `#chip=hot`, `#chip=confirmed`, `#t=<token mint>` (a coin), `#v=alerts`, `#v=paper`, `#v=getalerts`. The page is white by default; the moon button switches to dark mode.
Alerts stay in preview mode (`ALERTS_DRY_RUN=true`). Never enable real sending on camera.

| Time | Screen | Voice-over |
|---|---|---|
| 0:00-0:15 | The home screen: header sentence, chips, first cards | "Solana launches thousands of memecoins a day, and by the time one trends the money is already in. Memecoins move in narratives, and a theme heats up before its biggest coins do. Tailwind answers one question: what should I look at right now?" |
| 0:15-0:40 | Read the header sentence aloud, open the **Themes** strip (arrows, heat strip), pick a theme, then the **Hot now** chip | "Every five minutes it reads CoinGecko's onchain data and says which theme is heating up and how many coins are worth a look. Themes are just context: they sit in this slim strip, not in a separate page." |
| 0:40-1:10 | One coin row: point at the market cap (Low cap tier, 🌱 Early under $50K), the badges, the one-line story, the mini price line, copy the CA. Show the Low / Mid / High chips | "Every coin shows its market cap and gets its own story, right under its ticker, built only from real data: its CoinGecko description, price and volume, holders. Strong, Watch, Weak or Avoid in plain words, and whether outside sources back it up. Full contract address, one tap to copy." |
| 1:10-1:55 | Tap the card: The story, Why it could run, Risks, When to get out, Sources; open **More data** briefly | "Short sections, no jargon. Why it could run and the risks come from the numbers. 'When to get out' gives exact levels. Sources are real links: news headlines, DexScreener, CoinGecko trending, and when nothing is found it says so. An unconfirmed coin can never be Strong." |
| 1:55-2:15 | **Confirmed** chip, then ☆ a coin and open the **Watchlist** chip | "The Confirmed chip shows only coins an outside source backs. Star a coin to keep it in your watchlist, saved in your browser." |
| 2:15-2:35 | Footer: **Alerts preview**; header **Get alerts** (Low / Mid / High tiers, Telegram deep link) | "Alerts are just as short: nine lines in Telegram. Ticker, conviction, confirmed badge, one-line story, three numbers, one risk, the exit, and the address to tap and copy. It is a preview here: nothing is sent." |
| 2:35-2:52 | Footer: **Paper trades**, the backtest table; point to the n column and the "small sample" labels | "Paper trade first: a read-only Jupiter quote and a simulated position with take-profit, stop-loss and max hold, charged 1% in costs. No wallet, no signing. The backtest counts rugs as minus 100% and shows its sample size. This is a sanity check, not proof of an edge." (Read the real numbers off the screen.) |
| 2:52-3:00 | Footer: the "Powered by CoinGecko API" badge and the disclaimer. Then the repo URL; optionally flip to dark mode and open **Get alerts** | "Data by CoinGecko API. Open source at github.com/73lv/tailwind-scanner. Paper trade first." |

## Recording tips
- 1080p, browser zoom 90-100%, hide bookmarks and other tabs. Never show a terminal with environment variables or the key.
- If a Jupiter quote fails on screen (illiquid coin), pick another coin. Do not edit numbers.
- Confirmation needs internet access to the news and social sources. Reddit and CryptoPanic often answer 403 from servers and are skipped, which the Sources section shows. Pick a coin with a news headline or DexScreener profile for the detail shot.
- The themes heat strip needs 30+ minutes of history to show cooling and heating.
- Keep claims to what the screen shows: no profit claims.
