# Tailwind

**Tailwind** is a Solana memecoin **early-narrative scanner** for the CoinGecko API x Superteam *Long Tail* hackathon (Trading track): it shows which narrative is heating up *before* it peaks, and what could go wrong with every coin it picks.

## Why Tailwind wins

**The problem.** Solana launches thousands of memecoins a day. By the time a single coin trends on a chart, the money that made it trend is already in. Traders chase coins one at a time, with no way to tell a real narrative from a one-off pump, and the risk (thin liquidity, concentrated holders, mint authority) is buried in five different tabs.

**The insight.** Memecoins move in *narratives*: animals, AI, politics, holidays. Narratives rotate in waves, and the **theme heats up before its biggest coins do**. Detecting the rotation early beats chasing individual coins, and a coin only deserves attention if its narrative is accelerating *and* its risk checks out.

**What Tailwind does**
- **Sees the rotation.** Every 5 minutes it groups Solana tokens into 7 broad themes (one primary theme per coin) and shows which theme is **heating or cooling** against 30 minutes ago, as a live heat strip plus a score sparkline per theme.
- **Tells each coin's own story.** Every pick gets a coin narrative (what it is, why now, who is paying attention, its arc so far) **checked against news and social sources**, a transparent 0-100 score, a conviction label (HIGH / MEDIUM / LOW / AVOID, never HIGH when unconfirmed), a thesis with bull case, bear case and exactly what would **confirm or invalidate** it, the full token contract address, and every risk flag in plain words. No LLM, no invented facts.
- **Alerts and proves itself.** Optional alerts (Telegram first; Discord, webhook, X) fire when a coin crosses the bar, upgrades, or its theme turns RISING, and follow up when the thesis is invalidated or confirmed. A paper-trade ledger with live Jupiter quotes and an honest backtester show what the signal actually did. Dry-run by default, no wallet, no signing.

**How it uses the CoinGecko API.** CoinGecko is the product, not a decoration: onchain `trending_pools`, `new_pools` and `pools` find candidates; `categories` and `categories/{id}/pools` drive narrative discovery and the category momentum panel; `tokens/{addr}/info` and `top_holders` power the risk checks and the thesis; pool `ohlcv` draws the candles and feeds the backtest; `simple/token_price` marks paper trades; `/key` reports plan and credits. Every API call is served by CoinGecko and each scan says so ([endpoint table below](#how-coingecko-api-is-used)).

> **Data by Coingecko API.** Not financial advice. Paper trade first.

## The dashboard (no build step, Python stdlib only)
Five tabs, deep-linkable through the URL hash (`#tab=tokens&chip=trending`, `#t=<token mint>` opens a coin):

| Tab | What you get | Filter chips |
|---|---|---|
| **Narratives** | hero strip (top rising theme + top 3 coins), the **narrative rotation heat strip** (green = heating, red = cooling, per scan), theme cards with sparklines, CoinGecko category momentum | Rising, Cooling, New, one per theme |
| **Tokens** | sortable signals table: score, conviction, stage, liquidity, volume acceleration, holders, risk flags, CA with copy button; click a row for the coin narrative and thesis drawer | filter icon (theme, conviction, stage, min liquidity, max age), Trending, New, Most held, High conviction, **Confirmed**, Low risk, per theme |
| **☆ Watchlist** | starred coins with price change since you starred them (stored in your browser only) | Up / Down since starred |
| **Alerts** | the alert feed: Telegram-style preview with buttons, plus Discord / webhook / X renderings, DRY-RUN badges; a live preview of the next alert when the feed is empty | New signal, Upgrade, Theme rising, Confirmed, Invalidated |
| **Paper trades** | ledger with live P&L and the signal backtest | Open, Closed, Winners, Losers |

Responsive: tables scroll horizontally on phones with the star and token columns pinned; loading skeletons and empty states everywhere.

![Narratives and the rotation heat strip](docs/screenshots/01-narratives-rotation.png)

| Tokens: filterable table with narrative hook and Confirmed badge | Drawer: coin narrative first (here a CONFIRMED coin with real headlines), then thesis |
|---|---|
| ![tokens](docs/screenshots/02-tokens-signals.png) | ![thesis](docs/screenshots/03-token-thesis.png) |

| Alerts (dry-run): coin story and confirmation on top, source buttons | Paper trades and backtest | Mobile |
|---|---|---|
| ![alerts](docs/screenshots/04-alerts-telegram.png) | ![paper](docs/screenshots/05-paper-backtest.png) | ![mobile](docs/screenshots/06-mobile.png) |

## What it does
1. **Collects** Solana pools: trending (5m/1h/6h/24h), new pools, top by volume, plus pools from the hottest CoinGecko onchain *categories*.
2. **Scores** each token: volume acceleration, txn growth, buy pressure, liquidity quality, participation, age and price trend, minus risk penalties.
3. **Enriches** the top candidates (Analyst plan) with token info and top holders: GeckoTerminal score, mint/freeze authority, honeypot, dev holding,
   holder concentration (excluding LP wallets) and CoinGecko categories.
4. **Groups** every token into exactly **one broad theme** (see below) and scores each theme: rank, score, volume acceleration, share of early tokens, velocity.
5. **Remembers** every scan in SQLite, so narratives and tokens get **velocity**: score / volume / member change vs ~30 min ago (`RISING`, `STEADY`, `COOLING`, `NEW`). Velocity only appears when real history exists.
6. **Shows** it all in a local five-tab dashboard (Narratives with a rotation heat strip, Tokens, Watchlist, Alerts, Paper trades) that auto-refreshes, with per-token 5-minute candles from CoinGecko pool OHLCV.
7. **Explains** every signal and narrative in plain words ("In plain words"), built from deterministic templates over the same numbers. No LLM, no invented facts.
8. **Paper trades**: open a paper position from any token (size in USD or SOL, take-profit / stop-loss / max hold). Tailwind shows a live, read-only
   Jupiter quote (SOL -> token: expected out, price impact, route) and a `jup.ag` link. Positions are marked to market with CoinGecko token prices
   on every scan, close automatically at TP / SL / max hold, and P&L includes an assumed 1% round-trip cost. **No wallet, no signing, no real trades.**
9. **Backtests** the signal on what really happened: for every token that first crossed a score threshold (any score, >=40, >=50, >=60), by stage,
   it fetches CoinGecko 1-minute pool OHLCV and measures the forward return at +15m / +1h / +4h, hit rate, median and mean (gross and net of 1% costs),
   max drawdown and run-up. Rug-like candles (liquidity pulled) are counted as -100%. Groups with fewer than 10 events are labelled `small sample`.

## Narrative themes (one primary theme per coin)
Overlapping labels like "cat, dog, animal, cat coin" are collapsed into 7 broad themes plus an unthemed bucket. Each coin gets **one** primary theme from its name/symbol
and its CoinGecko categories (+2 points per distinct name keyword, +3 per mapped CoinGecko category; highest wins; ties go to the earlier theme in this table, so any cat or dog coin lands on Animal).
Theme stats (rank, score, velocity, siblings) are computed at theme level. Raw CoinGecko categories are kept only as a small detail line in the token drawer, and
launchpad / generic categories (`pump-fun`, `*-launchpad`, `solana-meme`, ...) carry no theme.

| Theme | What maps here (keywords in name/symbol, plus CoinGecko category ids) |
|---|---|
| **Animal** | cat, dog, doge, inu, shiba, pepe, frog, bonk, wif, bear, bull, ape, goat, penguin, hippo... and compounds like `gigacat`; categories `animal`, `cat`, `dog`, `doge`, `inu`, `pepe`, `goat`, `chicken`... |
| **Tech / AI** | ai, agent, gpt, grok, claude, anthropic, llm, depin, infra, compute, privacy, zk, oracle...; categories `ai`, `ai-agents`, `depin`, `data`, `technology`... |
| **Politics / Celebrity** | trump, maga, biden, elon, election, president, mrbeast, kanye, epstein...; categories `donald-trump`, `us-presidential-election-*`, `celebrity`, `influencer` |
| **Holiday / Seasonal** | santa, xmas, christmas, new year, halloween, easter, snow, elf...; categories `christmas`, `holiday`, `halloween`... (so a name word like "santa" lands here, not in its own narrative) |
| **Gaming / Anime** | game, gaming, gamefi, anime, pokemon, mario, minecraft, gta...; categories `gaming`, `gamefi`, `pokemon-themed`, `metaverse` |
| **Finance / DeFi** | defi, swap, yield, stake, perp, rwa, stock, stonk, xstock, securities, treasury, gold, kamino, jupiter...; categories `defi`, `commodities`, `stock-paired-tokens`, `prestocks`, `wall-street-bets` |
| **Culture / Memes** | meme, wojak, chad, npc, troll, tiktok, pizza, god, karma, moon, space, alien...; categories `wojak`, `religion`, `emoji`, `astrology`, `space-themed` |
| **Other / Unthemed** | nothing matched. It is a bucket, never ranked as a narrative |

The full word lists live in `scanner/themes.py` (`WORDS`, `CAT_RX`). History: older scans stored name/word-cluster narratives, so the first run remaps every stored scan to themes from its stored signals
(original rows are kept in table `narratives_v1`), which keeps velocity comparisons valid. Bump `themes.VERSION` to re-map after editing the lists.

## Coin narrative: the story of each coin (and how it is confirmed)
A theme is only context. Every flagged coin gets **its own narrative**, shown **first** in the drawer (before the Thesis), as the one-liner in the Tokens table, as a 2-line story near the top of each alert, in `--explain`, the markdown report and the JSON output (`narrative` object per signal). The theme shrinks to a small tag.
It is deterministic (templates over real fields, stored snapshots and cited sources; no LLM) and never invents events, tweets or news. A short paragraph (2-4 sentences) plus structured fields:
- **What it is**: the CoinGecko description, website, X / Telegram and categories. With no description it says **"No project description on CoinGecko"**. A concept is inferred from the *name* only when the name literally contains a known word (for example "Santa Claudia" contains "santa", so: *Santa Claus / a Christmas character (inferred from the name only)*), and every such sentence is labelled as an inference. Ticker-equals-initials is labelled the same way.
- **Why now / catalyst**: launch age, price and volume surge, buyer share, **holder growth between scans** (from stored snapshots), liquidity added since first seen, on CoinGecko onchain trending / new-pool lists, whether it rides a rising or top-3 theme, and any news headline found.
- **Community and attention**: socials present or missing, holder count and growth, pools seen, and **copycat mints with the same symbol** (flagged as a risk: verify the mint).
- **Story arc**: first seen at scan N at price / liquidity / FDV, now, stage progression and peak score.

### Confirmation layer: news and social sources
Each coin is checked against off-chain sources (stdlib, cached 45 min in SQLite, rate-limited per host, **every source optional and failing gracefully**):

| Source | What it adds | Notes |
|---|---|---|
| CoinGecko `/search/trending` | the coin is on the trending coins list | matched by CoinGecko coin id, never by ticker alone (a copycat ticker does not count) |
| CoinGecko `/news` | headlines naming the coin or listing its coin id | Pro plan |
| Google News RSS | headlines about the coin (last 7 days) | publisher, URL and time are stored as returned |
| DexScreener (public API) | token profile (website / socials) and boosts for the exact mint | boosts are **paid promotion** and are labelled so |
| Reddit search JSON | posts naming the mint or `$TICKER` | public JSON is often blocked for servers (HTTP 403): then skipped |
| CryptoPanic | crypto news posts | needs `CRYPTOPANIC_TOKEN`; the free public endpoint answers 403, then skipped |
| X API v2 recent search | posts naming the mint or `$TICKER` | **off unless `X_BEARER_TOKEN` is set**; never logged or stored |

Matching is conservative: the exact contract address, an exact `$TICKER`, the full project name **plus** a crypto word in the same headline, or a 4+ letter ticker in capitals plus a crypto word. Common words ("cat", "gold", "ai") and names under 5 letters never match alone.
Result: **CONFIRMED** (2+ independent sources matched), **PARTIAL** (1), **UNCONFIRMED** (sources answered, nothing matched: on-chain only) or **UNKNOWN** (no source reachable / not checked). On-chain trending lists, trending categories of the same theme and headlines about a concept (for example "Donald Trump" for a Trump-named coin) are shown as *context* but **do not count**, because they are not about the coin.
The narrative cites what sources say, for example *Riding news: "Official Trump Memecoin Jumps 40%, Outpacing Bitcoin" (The Defiant, 31h ago)*. Telegram shows `✅ Confirmed by: Google News (The Defiant), DexScreener profile` with the source links as buttons. The Tokens table has a **Confirmed** badge column and chip, and **an unconfirmed (or unchecked) coin can never be HIGH conviction**. Only the best-scoring coins are checked each scan (`SOURCES_MAX_PER_SCAN`, default 10); `SOURCES_ENABLED=false` switches the layer off.
Honest expectation: a brand-new memecoin rarely has press. Most coins will be UNCONFIRMED or PARTIAL (a DexScreener profile), and that is the point: the badge tells you when a story is on-chain only.

## Thesis for every coin
Below the narrative, the drawer shows the **Thesis** (the Tokens table keeps a conviction badge; `--explain`, the markdown report and the JSON output include it as `thesis`).
It is deterministic: templates over real fields only. Where a field is missing, the thesis says it is missing.
- **Theme context**: the coin's one primary theme with the evidence that put it there (name words, CoinGecko categories), its **rank** among the themes, score and **velocity** (RISING / STEADY / COOLING / NEW vs 30 minutes ago, shown only when real history exists), plus **sibling tokens** in that theme (JSON: `theme_context`).
- **Bull case**: narrative heat, stage, volume acceleration, buy pressure, holder spread, liquidity, score momentum, GeckoTerminal trust score, disabled mint/freeze authority. A factor only appears when its number clears a stated threshold.
- **Bear case / risks**: every risk flag, holder concentration (or "unknown"), mint/freeze status, overextension, thin liquidity, cooling theme, no siblings in the theme, very young pool, no website/socials.
- **What would confirm it / invalidate it**: concrete thresholds anchored to today's numbers (for example liquidity holding above 80% of today's level, or dropping below 60%, 15-minute volume vs its 1-hour pace, buy share, the theme turning COOLING, score under 40). These are Tailwind rules of thumb, not predictions.
- **Conviction** (HIGH / MEDIUM / LOW / AVOID): from the score (60+ / 45-59 / under 45), minus one step for severe flags (mint or freeze authority, holder concentration, whale, low liquidity, sell pressure, dev holding) and one more for 3+ severe flags or an already-extended move. It is capped at MEDIUM when holder concentration is unknown **or when the coin has no off-chain confirmation (UNCONFIRMED / UNKNOWN)**, and forced to AVOID for a honeypot, a dumping price or a FADING stage. The basis is printed next to the label.

## Social alerts (optional, off by default)
`scanner/alerts.py` can push signals to linked socials so a channel tells a story over time. **Telegram is the primary, richest channel**; Discord, a generic JSON webhook and X are secondary opt-in channels.
Everything is configured by environment variable *names* listed in `.env.example` (values live only in your own untracked `.env` / environment).

- **Safe by default.** `ALERTS_ENABLED=false`; and when enabled, `ALERTS_DRY_RUN=true`: alerts are rendered, stored in SQLite, logged and shown in the dashboard **Alerts** tab, and **nothing is sent**. A real send needs `ALERTS_ENABLED=true`, `ALERTS_DRY_RUN=false`, the channel's enable flag and its credentials. Secrets are never logged, stored or rendered (errors log the channel and HTTP status only).
- **Triggers** (all configurable): a coin crossing `ALERTS_MIN_SCORE` (default 60, never for AVOID / EXTENDED / FADING), a **conviction upgrade** to `ALERTS_MIN_CONVICTION`, a **theme turning RISING**, and **follow-ups** on a flagged coin: when its thesis is **invalidated** (liquidity under 60% of the level at alert, DUMPING, HONEYPOT, score under 40) or **confirmed** (30+ min later: liquidity held at 80%+, buys over 50%, score within 10 points, theme not cooling). Follow-ups are sent as a **threaded reply** to the original Telegram message.
  Per-token cooldown (`ALERTS_COOLDOWN_MIN`), per-theme cooldown, dedupe and an hourly rate limit (`ALERTS_MAX_PER_HOUR`) are kept in SQLite.
- **Telegram** (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`): HTML message that opens with a **1-2 line story of the coin** and its confirmation (`✅ Confirmed by: ...`, `🟡 Partly confirmed`, or `⚪ Unconfirmed: on-chain only`), then exact numbers (score, 1h/6h price change, liquidity, volume and pace, buy %, top-10 holders %, holder count, age), theme with rank and velocity, conviction and its reason, one bull line, one bear line, the invalidation level, and the **full contract address in a `<code>` tag (tap to copy)**; inline buttons **Chart / Jupiter quote / Dashboard** plus up to 2 source links (`📰 Reuters`) (Telegram rejects non-https buttons, so set `ALERTS_DASHBOARD_URL` to a public https URL for the Dashboard button to appear in live sends).
- **X** (`ALERTS_X_ENABLED=false` by default; your own OAuth 1.0a keys `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_TOKEN_SECRET`, signed with the stdlib): at most 280 characters, lowercase, short lines, no hashtags or emoji, full CA on its own line.
- **Discord** (`DISCORD_WEBHOOK_URL`) and **generic webhook** (`ALERTS_WEBHOOK_URL`, JSON POST with the full structured alert) use the same content.
- `python3 scan.py --test-alert telegram|discord|webhook|x|all` renders one sample for the current top signal (and only sends if you turned dry-run off and set credentials). `scripts/watch_start.sh` runs the watcher with alerts in dry-run.

Example (Telegram, dry-run, real data from the live scan):
```
🟢 NEW SIGNAL · FUNNY
Funny Money

Story: Funny Money (FUNNY): Bitcoin is not magic, funny money. (per its CoinGecko description)
Why now: Launched 36.6 hours ago; Price +10% in the last hour on $5.9K of volume (0.4x its 1-hour pace ...).
🟡 Partly confirmed (1 source): DexScreener profile, DexScreener boost (paid promo)

Theme: Finance / DeFi #2 of 6 · RISING (+7.6 pts, vol +397%)
Score 49.6 · BUILDING · Conviction MEDIUM
score 49.6 (45-59); off-chain: partial by 1 source
...exact numbers, Bull / Bear / Invalidates lines...
CA (tap to copy): <full mint address in a code tag>
[Chart] [Jupiter quote] [Dashboard]   [🔗 DexScreener]
```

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
Other commands:
```bash
python3 scan.py --top 20 --json out.json --md report.md   # reports (MD includes an "In plain words" section)
python3 scan.py --explain                                 # plain-language summaries + full thesis for the top signals (--explain-n N)
python3 scan.py --history Animal                          # stored theme history
python3 scan.py --ledger                                  # mark and print the paper-trade ledger
python3 scan.py --backtest                                # run the signal backtest (also refreshed by the watcher about hourly)
```
Dashboard API: `GET /api/overview`, `/api/token/<addr>` (includes `thesis`), `/api/paper`, `/api/jupiter/quote?mint=..&unit=usd|sol&size=..`, `/api/backtest`;
`POST /api/paper/open`, `/api/paper/<id>/close`, `/api/backtest/run` (JSON only, same-origin check). Add `#t=<token address>` to the URL to open a token.

Tests (stdlib, no network): `python3 tests/run_all.py`

## How CoinGecko API is used
CoinGecko data is the product: every number on screen comes from these endpoints (base `https://pro-api.coingecko.com/api/v3/onchain`, header `x-cg-pro-api-key`).
| Endpoint | Use in Tailwind | Plan |
|---|---|---|
| `networks/solana/trending_pools?duration=5m/1h/6h/24h` | attention / momentum candidates | all* |
| `networks/solana/new_pools` | freshly launched pools | all* |
| `networks/solana/pools?sort=h24_volume_usd_desc` | baseline of active pools | all* |
| `categories` | category momentum (1h / 6h volume change) shown in the dashboard and used for discovery | Analyst+ |
| `categories/{id}/pools` | Solana pools in the hottest categories (narrative-driven discovery) | Analyst+ |
| `networks/solana/tokens/{addr}/info` | GT score, mint/freeze authority, honeypot, dev holding, categories, holders; description, website and socials for the thesis | Analyst+ |
| `networks/solana/tokens/{addr}/top_holders` | holder concentration excluding LP wallets | Analyst+ |
| `networks/solana/pools/{addr}/ohlcv/minute` | 5-minute candles for the token detail chart; 1-minute candles (`before_timestamp`) for the backtester | Analyst+ |
| `simple/networks/solana/token_price/{addrs}` | marks open paper trades to market; SOL price for USD -> SOL sizing | all* |
| `/key` | plan and credit usage at watcher start | all |

\*Keyless access on `api.coingecko.com` is partial. Without a key the client falls back to the public GeckoTerminal API (also operated by CoinGecko)
and records which source served each call. With a key there is no fallback, and each scan prints `All calls served by CoinGecko API: YES`.
Enrichment is cached in SQLite (60 min; 10 min while holder data is not indexed) and the watcher uses roughly 15-40 calls per 5-minute scan, far below 500 requests/min.
The API key stays server-side: the dashboard proxies OHLCV and never sends the key to the browser.

## How Solana is used
All data is Solana onchain DEX data (network id `solana`: Raydium, Orca, Meteora, Pump.fun-launched pools and more): pools, token authorities,
holders and OHLCV. Tailwind judges Solana-specific risks directly: mint and freeze authority, LP wallets vs real holders, Pump.fun launch graduation,
very new pools. Paper entries are priced with a live **Jupiter** quote (`lite-api.jup.ag/swap/v1/quote`, read-only, SOL mint
`So111...112` -> token mint) and link to `jup.ag/swap/SOL-<mint>`. Tailwind never connects a wallet or signs a transaction.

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
`categories.py`, `store.py` SQLite history, `dashboard_data.py`, `paper.py` ledger, `jupiter.py`, `backtest.py`, `explain.py`, `thesis.py` thesis + theme context, `coinstory.py` coin narrative, `confirm.py` news / social confirmation, `themes.py`, `alerts.py`, rotation in `dashboard_data.py`) · `tests/` · `samples/` real output · `docs/screenshots/` · `PLAN.md` build plan.

## Backtest snapshot (honest)
First real run, 3 Dec 2026, from 18 stored scans over ~80 minutes (01:41-02:58 Lagos, UTC+1), 1-minute CoinGecko OHLCV, net of 1% costs:

| Group | Horizon | Events (n) | Median gross | Mean net | Net hit rate | Rugs |
|---|---|---|---|---|---|---|
| all signals | 15m | 106 | +0.5% | +8.8% | 46% | 6 |
| all signals | 1h | 68 | +1.2% | -8.7% | 52% | 6 |
| score >= 50 | 15m | 21 | +4.8% | +14.6% | 71% | 2 |
| score >= 50 | 1h | 13 | +4.8% | +3.4% | 69% | 0 |
| score >= 60 | 15m | 5 | +7.6% | +1.5% | 80% | 0 (small sample) |

This is one session, with small and overlapping samples and no 4h windows yet. It is **not** evidence of an edge. Mean returns are
dominated by a few huge moves and rugs; the median is the more honest number. The dashboard shows the latest run.

## Limits and honesty
Scores are heuristics, not predictions, and no profit is claimed. Pump.fun names are noisy, and many coins stay `Other / Unthemed` because no keyword or category matched. CoinGecko category ids
span all networks, so only Solana pools are kept. Built during the hackathon window (from 1 Dec 2026).

Data by Coingecko API.
