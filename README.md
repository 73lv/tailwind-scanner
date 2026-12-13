# Tailwind

> **Current behaviour (Dec 2026).** The thesis on each card is built only from X: the posts the xwatch feed ingests for the coin, X-search candidate posts, and the post its own X link cites. Website text, token-page descriptions, news and CoinGecko categories are not inputs. It follows one shape (up to 3 lowercase lines): *there's chatter on x about quantum security, so i think $PQC could run as a quantum security play.* / *there's signs of real buying, ...* (only when buys are at least 1.15x sells) / *most importantly, @handle posted about ...* (dropped when the post cannot be restated; the coin's own account is skipped). A coin with no clear X subject gets one line: *no clear story on x yet, it's just trading on momentum.* A handwritten thesis pushed to `POST /api/xwatch/ingest` (optional `theses` array, same ingest token) takes priority for 6 hours (`thesis_source` is `written` or `template`). `GET /api/xwatch/thesis-queue` lists the non-junk coins a writer should cover. The live list has three **market cap tiers** (FDV fallback; no cap data is kept and counts as Low): **Low $2K-$20K**, **Average $20K-$150K**, **Higher $150K-$500K**. Low and Average meet at $20K (which counts as Average), and coins above $500K are excluded. The page has a Low / Average / Higher switch (default Low). Each tier has its own junk liquidity floor: **$3K Low, $10K Average, $25K Higher**. Env overrides: `LOW_CAP_MIN`/`LOW_CAP_MAX`, `AVG_CAP_MIN`/`AVG_CAP_MAX`, `HIGH_CAP_MIN`/`HIGH_CAP_MAX`, and `JUNK_MIN_LIQ` (Low floor), `JUNK_MIN_LIQ_AVG`, `JUNK_MIN_LIQ_HIGH`. To fill the bigger tiers the scan also reads trending page 2 for 1h/6h/24h and 3 pages of top Solana pools by volume. The page has the chips **All** (default), **Hot now**, **New** and **Watchlist**, the themes dropdown and the "Show all (N hidden)" toggle.

**Tailwind** is a Solana memecoin **early-narrative scanner** for the CoinGecko API x Superteam *Long Tail* hackathon (Trading track): it shows which narrative is heating up *before* it peaks, and what could go wrong with every coin it picks.

## Why Tailwind wins

**The problem.** Solana launches thousands of memecoins a day. By the time a single coin trends on a chart, the money that made it trend is already in. Traders chase coins one at a time, with no way to tell a real narrative from a one-off pump, and the risk (thin liquidity, concentrated holders, mint authority) is buried in five different tabs.

**The insight.** Memecoins move in *narratives*: animals, AI, politics, holidays. Narratives rotate in waves, and the **theme heats up before its biggest coins do**. Detecting the rotation early beats chasing individual coins, and a coin only deserves attention if its narrative is accelerating *and* its risk checks out.

**What Tailwind does**
- **Sees the rotation.** Every 5 minutes it groups Solana tokens into 5 broad themes (one primary theme per coin) and shows which theme is **heating or cooling** against 30 minutes ago, in a one-line headline and a slim themes strip.
- **Tells each coin's own story.** Every pick gets a coin narrative (what it is, why now, who is paying attention, its arc so far) **checked against news and social sources**, a transparent 0-100 score, a conviction label in plain words (Strong / Watch / Weak / Avoid; never Strong when unconfirmed), a thesis with bull case, bear case and exactly what would **confirm or invalidate** it, the full token contract address, and every risk flag in plain words. No LLM, no invented facts.
- **Alerts and proves itself.** Optional alerts (Telegram first; Discord, webhook, X) fire when a coin crosses the bar, upgrades, or its theme turns RISING, and follow up when the thesis is invalidated or confirmed. A paper-trade ledger with live Jupiter quotes and an honest backtester show what the signal actually did. Dry-run by default, no wallet, no signing.

**How it uses the CoinGecko API.** CoinGecko is the product, not a decoration: onchain `trending_pools`, `new_pools` and `pools` find candidates; `categories` and `categories/{id}/pools` drive narrative discovery and the category momentum panel; `tokens/{addr}/info` and `top_holders` power the risk checks and the thesis; pool `ohlcv` draws the candles and feeds the backtest; `simple/token_price` marks paper trades; `/key` reports plan and credits. Every API call is served by CoinGecko and each scan says so ([endpoint table below](#how-coingecko-api-is-used)).

> **Powered by CoinGecko API.** Not financial advice. Paper trade first.

## The dashboard (no build step, Python stdlib only)
**One screen, answer in 5 seconds.** A CoinGecko-style layout (white by default, a dark-mode toggle, signature green accent, our own Tailwind logo): a slim header (logo, live dot, one sentence such as *"Tech / AI is heating up · 4 coins to watch"*, **Get alerts**), rounded filter pills (**All, Hot now, Confirmed, New, ☆ Watchlist** plus a theme dropdown), the **market-cap tiers** (Low / Mid / High) and a list of **coin rows**, best first. No tabs.

- **Each row** shows rank, logo (the token image from the API, or an initial), ticker and name, price, 1h change, market cap (or FDV, labelled), liquidity, a mini price line over the last scans, a conviction badge in plain words (**Strong / Watch / Weak / Avoid**), a confirmed badge (**✅ Confirmed / ◐ Partial / — Unconfirmed**), the **one-line story of that coin right under the ticker** (max ~120 chars, only real data), three numbers (1h price, liquidity, holders), the short contract address with a copy button, a star, and a small theme tag.
- **Tap a card** for the detail panel: **The story, Why it could run, Risks, When to get out, Sources** (short bullets), then a collapsed **More data** (all numbers, chart, Jupiter quote and paper trade).
- **Themes** are a slim collapsible strip at the top (theme name plus a heating / cooling arrow; expand it for the rotation heat strip). Tap a theme to filter. There is no Narratives tab or page: the narrative lives under each coin.
- **Alerts preview** and **Paper trades** are footer links that open a side sheet.
- Internal codes become plain words in the UI and alerts (HIGH→Strong, MEDIUM→Watch, LOW→Weak, AVOID→Avoid; BUILDING→Gaining momentum, EXTENDED→Already pumped, FADING→Losing steam, EARLY→Just starting, MATURE→Settled). The JSON / API fields keep the codes and add a `card` and `plain` object.
- Deep links through the URL hash: `#chip=hot`, `#theme=Tech%20%2F%20AI`, `#t=<token mint>` (opens a coin), `#v=alerts`, `#v=paper`, `#v=getalerts`. Dark mode: the moon button (remembered), or `?theme=dark`. Mobile friendly, auto-refresh every 30 s.

| Home | Coin detail | Alert preview | Mobile |
|---|---|---|---|
| ![home](docs/screenshots/01-home.png) | ![detail](docs/screenshots/02-coin-detail.png) | ![alerts](docs/screenshots/03-alert-preview.png) | ![mobile](docs/screenshots/04-mobile.png) |

| Dark mode | Get alerts on Telegram |
|---|---|
| ![dark](docs/screenshots/05-dark-mode.png) | ![get alerts](docs/screenshots/06-get-alerts.png) |

_Tailwind is an independent project. It is built on the CoinGecko API and is not an official CoinGecko product; the page footer carries a "Powered by CoinGecko API" badge linking to https://www.coingecko.com/en/api._

## What it does
1. **Collects** Solana pools: trending (5m/1h/6h/24h), new pools, top by volume, plus pools from the hottest CoinGecko onchain *categories*.
2. **Scores** each token: volume acceleration, txn growth, buy pressure, liquidity quality, participation, age and price trend, minus risk penalties.
3. **Enriches** the top candidates (Analyst plan) with token info and top holders: GeckoTerminal score, mint/freeze authority, honeypot, dev holding,
   holder concentration (excluding LP wallets) and CoinGecko categories.
4. **Groups** every token into exactly **one broad theme** (see below) and scores each theme: rank, score, volume acceleration, share of early tokens, velocity.
5. **Remembers** every scan in SQLite, so narratives and tokens get **velocity**: score / volume / member change vs ~30 min ago (`RISING`, `STEADY`, `COOLING`, `NEW`). Velocity only appears when real history exists.
6. **Shows** it on one simple screen of coin cards (see above) that auto-refreshes, with per-coin 5-minute candles from CoinGecko pool OHLCV in the detail panel.
7. **Explains** every signal and narrative in plain words ("In plain words"), built from deterministic templates over the same numbers. No LLM, no invented facts.
8. **Paper trades**: open a paper position from any token (size in USD or SOL, take-profit / stop-loss / max hold). Tailwind shows a live, read-only
   Jupiter quote (SOL -> token: expected out, price impact, route) and a `jup.ag` link. Positions are marked to market with CoinGecko token prices
   on every scan, close automatically at TP / SL / max hold, and P&L includes an assumed 1% round-trip cost. **No wallet, no signing, no real trades.**
9. **Backtests** the signal on what really happened: for every token that first crossed a score threshold (any score, >=40, >=50, >=60), by stage,
   it fetches CoinGecko 1-minute pool OHLCV and measures the forward return at +15m / +1h / +4h, hit rate, median and mean (gross and net of 1% costs),
   max drawdown and run-up. Rug-like candles (liquidity pulled) are counted as -100%. Groups with fewer than 10 events are labelled `small sample`.

## Market-cap tiers
Every coin shows its **market cap** (CoinGecko's `market_cap_usd`; when a fresh pool has none yet the **FDV** is used and labelled "FDV", never invented, and "?" when neither exists; for pump.fun style coins nearly all supply circulates, so FDV is about the market cap).

| Tier | Range | Notes |
|---|---|---|
| **Low cap** (default) | $10K - $100K | the early-narrative sweet spot; **🌱 Early** under $50K gets a rank boost |
| **Mid cap** | $100K - $500K | shown as "Mid cap" |
| **High cap** | $500K+ | |
| under $10K | not listed | stored in SQLite, never listed or alerted (mostly dust and rugs) |

The tier chips on the page are multi-select and remembered in the browser. Themes and the heat strip still count every coin of the scan. Env: `MIN_MCAP_USD=10000`, `MAX_MCAP_USD=100000` (Low max), `TIER_MID_MAX_USD=500000`, `EARLY_MCAP_USD=50000`. Shared alert channels stay Low-tier (`ALERTS_TIERS=low`); Telegram subscribers choose their own tiers. Discovery is widened for this (5 `new_pools` pages, trending page 2, min liquidity $5K), which finds about 15 to 20 coins per scan in the Low tier.

## Narrative hints (optional)
`scanner/hints.py` can read a JSON feed of narrative hints (`NARRATIVE_HINTS_PATH`; format in `docs/hints-format.md`, sample in `docs/hints-template.json`). The file is **read-only** for Tailwind and re-read whenever it changes. A **strong** match (the coin's exact contract address appears in a hint) counts as one independent "Narrative watch" confirmation source; a **weak** match (the ticker or name as a whole word inside an active meta, with theme agreement and a coin-age check) is context only and never counted. Hints fade after 24 to 48 hours. A hint that says the thesis broke, or that the coin was skipped for risk, shows as a risk and lowers conviction. "Active metas" from the feed boost their theme and show as a line under the themes strip. Without a feed nothing changes. On the public deployment the feed is not set.

## Telegram subscriptions
One Tailwind bot (`TELEGRAM_BOT_TOKEN`, created with @BotFather) can serve many people. On the site, **Get alerts** lets a visitor pick tiers and press **Connect Telegram**, which opens `t.me/<bot>?start=<one-time code>`; the code carries the chosen tiers (single use, expires in an hour). In Telegram: `/start`, `/tiers`, `/themes`, `/minconviction`, `/pause`, `/resume`, `/status`, `/stop`. Subscribers live in SQLite (chat id + choices only). Each subscriber gets the same short alert format with buttons (Chart, Jupiter, Tailwind page) filtered by their tiers, themes and minimum conviction, with a per-chat hourly cap (`TELEGRAM_MAX_PER_CHAT_HOUR`), dedupe, spacing between sends and 429 `retry_after` handling; a chat that blocks the bot is deactivated. Long-polling by default, optional webhook (`PUBLIC_URL` + `TELEGRAM_WEBHOOK=1`).

- With no token the site says **"Telegram alerts coming soon"** and nothing runs.
- Subscriber alerts are rendered **dry-run** (visible under Alerts preview) until `TELEGRAM_LIVE=1`.
- One bot token can serve both the DM alerts and the group calls. Telegram allows a single update consumer per token, so `scanner/tgingress.py` routes everything through the calls webhook (private chats and inline buttons to the DM bot, groups to the calls bot). If that webhook cannot be registered, one polling loop does the same job. Group calls need a scanner score of `CALLS_MIN_SCORE` (default 30).
- The subscription bot runs only on a public deployment (`TAILWIND_PUBLIC=1`) or with `TELEGRAM_SUBSCRIPTIONS=1`, so a token that merely sits in a developer shell is never polled.

## Deploy (public web app)
One process does everything: the dashboard, the scanner (embedded thread, `TAILWIND_EMBEDDED_WATCHER=1`) and the Telegram bot. Public mode (`TAILWIND_PUBLIC=1`) is **read-only**: the watchlist lives in the visitor's browser, paper trading is hidden, POST endpoints return 403, visitors can only trigger a cached chart candle fetch (5-minute cache, counted against the budget), there is a per-IP rate limit (429 + Retry-After), the API key and environment are never exposed, and alerts stay dry-run. **API credit guard:** scan interval is never below 5 minutes and `TAILWIND_DAILY_CALL_BUDGET` (default 15000 calls per UTC day) pauses scanning when used up. `GET /healthz` reports state for health checks.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/73lv/tailwind-scanner)

- **Render** (free web service): the button above, or create a Web Service from this repo with the Python runtime, start command `python3 dashboard.py`, health check `/healthz` (all in `render.yaml`). Set `COINGECKO_API_KEY` (and `COINGECKO_PLAN=pro`) as environment variables in the Render dashboard, never in the repo. The free plan has no disk: history lives in `./data` and **resets on every redeploy or restart**, and a free service sleeps after about 15 minutes without visits (the embedded scanner sleeps with it and catches up when someone visits). Add a disk on a paid plan and set `TAILWIND_DB=/data/tailwind.db` to keep history.
- **Railway / Fly.io / any container**: `Dockerfile` (stdlib only, runs as a non-root user, binds `0.0.0.0:$PORT`, database in `/data`; mount a volume there). Railway reads the `Procfile` / Dockerfile; for Fly set `internal_port` to your `PORT` (8787 by default).
- Env knobs: `COINGECKO_API_KEY`, `COINGECKO_PLAN`, `TAILWIND_PUBLIC`, `TAILWIND_EMBEDDED_WATCHER`, `TAILWIND_SCAN_INTERVAL` (min 300), `TAILWIND_DAILY_CALL_BUDGET`, `TAILWIND_DB`, `PORT`, `PUBLIC_URL`, `ALERTS_ENABLED` / `ALERTS_DRY_RUN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_LIVE`, optional `NARRATIVE_HINTS_PATH`. See `.env.example`.
- Local check: `TAILWIND_PUBLIC=1 TAILWIND_EMBEDDED_WATCHER=1 TAILWIND_DB=/tmp/t.db PORT=8899 python3 dashboard.py`.

## Holder counts
Several coins can show nearly identical holder counts (for example 2,033 to 2,035). That is real data, not a bug: a shared cohort of wallets (snipers and bundled wallets) buys many rugged coins from the same launcher, so their holder counts match. The holder count is shown as reported by CoinGecko and never adjusted.

## Narrative themes (one primary theme per coin)
Overlapping labels like "cat, dog, animal, cat coin" are collapsed into 5 broad themes plus an unthemed bucket. Each coin gets **one** primary theme from its name/symbol
and its CoinGecko categories (+2 points per distinct name keyword, +3 per mapped CoinGecko category; highest wins; ties go to the earlier theme in this table, so any cat or dog coin lands on Animal).
Theme stats (rank, score, velocity, siblings) are computed at theme level. Raw CoinGecko categories are kept only as a small detail line in the token drawer, and
launchpad / generic categories (`pump-fun`, `*-launchpad`, `solana-meme`, ...) carry no theme.

| Theme | What maps here (keywords in name/symbol, plus CoinGecko category ids) |
|---|---|
| **Animal** | cat, dog, doge, inu, shiba, pepe, frog, bonk, wif, bear, bull, ape, goat, penguin, hippo... and compounds like `gigacat`; categories `animal`, `cat`, `dog`, `doge`, `inu`, `pepe`, `goat`, `chicken`... |
| **Tech / AI** | ai, agent, gpt, grok, claude, anthropic, llm, depin, infra, compute, privacy, zk, oracle...; categories `ai`, `ai-agents`, `depin`, `data`, `technology`... |
| **Politics / Celebrity** | trump, maga, biden, elon, election, president, mrbeast, kanye, epstein...; categories `donald-trump`, `us-presidential-election-*`, `celebrity`, `influencer` |
| **Gaming** | game, gaming, gamefi, pixel, pokemon, mario, minecraft, roblox, esport, gta...; categories `gaming`, `gamefi`, `pokemon-themed`, `metaverse` (anime-only names stay unthemed) |
| **Finance / DeFi** | defi, swap, yield, stake, perp, rwa, stock, stonk, xstock, securities, treasury, gold, kamino, jupiter...; categories `defi`, `commodities`, `stock-paired-tokens`, `prestocks`, `wall-street-bets` |
| **Viral** | decided from the story evidence, never the name: a fresh catalyst (an X post or news headline under 48h old, or a Narrative-watch ping) **plus** trending signals (CoinGecko trending, 2+ fresh headlines, news about what the name references, a DexScreener boost, holders +50% in an hour, high organic trading, 2+ copycats of the same thing). An unthemed coin moves to Viral with one signal, a coin with a keyword theme needs two. |

The theme comes from the story evidence first: if the cited post, the headlines about the coin or its site clearly point at one theme (a stricter word list than the name keywords, with the coin's own name stripped out), that theme wins and the name keywords are only a fallback. So 'Quantum Inu' citing a post about cryptography is Tech / AI, not Animal because of 'Inu'. A tie or no hit falls back to the name. A token-page description alone needs two matching words.

**The write-up (three short blocks per coin).** The dashboard detail and the Telegram alert show, in this order (the table rows show the first line only):
- **Narrative**: name, its tagline in quotes (from its site / token page), the broader meta it belongs to (a keyword or catalyst at least 3 coins of the scan share, for example "quantum meta", with the headline or post that meta runs on), its own X post (a post that states a figure is marked "(unverified)"), the market backdrop when BTC moved 3%+ or SOL 4%+ in 24 hours (CoinGecko, cached), and a credibility note (the poster is the coin's own account, "probably the dev"; the follower count only when `X_BEARER_TOKEN` is set).
- **Lead**: venue (DexScreener), market cap / FDV, 1h volume, liquidity, 5-minute and 1-hour change, buys vs sells, then the safety read from RugCheck's public report (holders, top 10 excluding the pool, mint / freeze revoked, creator balance, risks, insider wallets, "may be bundled" from 20) or, when RugCheck is unreachable, from the scan's own data. `RUGCHECK=false` turns the call off.
- **Thesis**: the play in one line, the conviction with its reason, "It dies if ...", then the copycat / vamp note ("Other copycat tickers (...) are all under $2K and dead, so use only this CA", or "It is a vamp of $X ($5.8K)").
No timestamps or relative times, no "meme coin", no "Why now", never an invented number: a missing field is left out. The dashboard header also shows the "Top narrative right now" (the biggest meta cluster and its lead coin's numbers).

**Free narrative sources** (no keys, all optional, `SIGNALS_ENABLED=false` switches them off; `scanner/signals.py`). Each is cached (Google Trends 6 h, press and Telegram pages 1 h, pump.fun 30 min), throttled per host and degrades on its own (a blocked host is remembered for 20 minutes and shown as "unreachable"):
- **Google Trends**: the public daily-trends RSS for US, GB, CA, AU, IN and NG. A meta keyword or a coin's reference term that is in a rising search (or the headline under one) adds "Google searches for “quantum” are rising" to the narrative and counts as a live-trend signal. The interest-over-time endpoint answers 429 without a browser session, so it is not used.
- **Public Telegram channels**: the `t.me/s/<channel>` web preview of a curated list of public Solana call channels (`CHANNELS`). A contract address in a channel's latest posts counts alone, a `$TICKER` needs 2 channels. It counts as a confirmation provider ("Mentioned in 3 public Telegram channels"). A mention is attention, not an endorsement.
- **Crypto press RSS**: CoinDesk, Cointelegraph, Decrypt and The Block. A headline naming the coin confirms it (provider "Crypto press"); a headline naming a meta keyword confirms the meta ("CoinDesk and The Block are covering “quantum”").
- **pump.fun**: the public live-stream list. pump.fun's king-of-the-hill and reply-count endpoints are not public (404 / 403) and are not used.
The best 10 candidates get every provider, the top 40 (`SOURCES_TOP_N`) also get these free ones. `GET /api/sources` shows which of them the server can reach right now. The tagline in a write-up is only a coin's own slogan (2 to 8 words, not a definition); a description from the token page or website is evidence and is never pasted, the narrative uses a short descriptor in our own words instead or none.

**Vamp / OG.** A coin that copies an earlier token on the same story is flagged: a near-identical name, the same ticker with a related name, or the same cited post, launched at least 2 minutes after a token that has real presence (market cap over $2K or liquidity over $1K). Candidates come from the same scan, the Jupiter token search (by ticker and by name) and, when Jupiter is down, the GeckoTerminal pool search; both are free and cached with the story for 6 h (`VAMP_SEARCH=false` turns the lookup off). A bare ticker clash with an unrelated name is not a vamp. The vamp gets a 🧛 Vamp badge in the header, a thesis line naming the original (ticker, market cap, short CA) with a link in the sources, and "Attention flows to the OG" under "Kills it". The earliest coin is marked 👑 OG with its vamp count. Same in the Telegram header and buttons.

**Age** sits in the header as a ⏱ badge (3m, 38h, 55d) on rows, the detail panel and the Telegram alert; the thesis never states how old the coin is, which launchpad it came from or who is pushing it (the cited post stays in the sources).
| **Other / Unthemed** | nothing matched. It is a bucket, never ranked as a narrative |

Holiday / Seasonal and Culture / Memes were removed (their coins re-classify into one of the themes or the unthemed bucket) and Gaming / Anime became **Gaming**; stored scans and alert history are re-mapped on first run. The full word lists live in `scanner/themes.py` (`WORDS`, `CAT_RX`). History: older scans stored name/word-cluster narratives, so the first run remaps every stored scan to themes from its stored signals
(original rows are kept in table `narratives_v1`), which keeps velocity comparisons valid. Bump `themes.VERSION` to re-map after editing the lists.

## The edge: a real narrative and thesis for every coin

In memecoins the story is the edge, so Tailwind reads the evidence for each coin and says plainly when there is none. `scanner/lore.py` (no LLM, nothing invented, every line quotes or links a real source):

- **Evidence per coin** (cached 6 h, researched for the top `LORE_MAX_PER_SCAN`=40 coins per scan, none of it costs CoinGecko credits): Jupiter token search (the X post the coin links, website, dev wallet audit, holder change, organic-trading score, launchpad), DexScreener profile, GeckoTerminal description, **the cited X post itself** (text, author and exact time through X oEmbed), the project website's title and description (public hosts only, size capped), plus the existing CoinGecko / Google News confirmation and the optional narrative feed. X search is not used (no X credentials).
- **A 2-3 sentence narrative**: what the coin is, why now (the catalyst), who is driving it (KOL, community). No evidence means *"No clear story found"*.
- **Narrative strength**: **Strong** (fresh catalyst + 2 independent sources), **Emerging** (a catalyst exists), **Thin** (links but no catalyst), **No clear story**. Scored from catalyst freshness, independent sources, social presence and ties to a live trend; the dashboard's "Why this rating" lists every point.
- **Used heavily**: rank +25 / +12 / -3 / -30; conviction is capped (no story = Weak, thin = Watch) and a strong story lifts it; coins with no story are hidden by default (tick *Show coins with no story*), never "hot", and never alerted.
- **Meme-native thesis**: the one-line play ("$X is riding @author's post, launched 6 min after it"), why it can run (organic attention, timing, holders, real comparables from the same scan), what must happen next (market cap, volume and holder levels, follow-through) and what kills it (liquidity and price levels, dev dump or serial launcher, story fade, copycats).
- Every contract address has a one-tap **Copy** button (dashboard rows and coin detail; always copies the full address, Clipboard API with a textarea fallback for http / older browsers, a "Copied" toast) and sits in a tap-to-copy code span in Telegram alerts.
- Clickable source links sit under every coin on the dashboard and as buttons on the Telegram alert.

## Coin narrative: the story of each coin (and how it is confirmed)
A theme is only context. Every flagged coin gets **its own narrative**, shown **first** in the coin's detail panel and as the one-line story under the ticker on every card, as a 2-line story near the top of each alert, in `--explain`, the markdown report and the JSON output (`narrative` object per signal). The theme shrinks to a small tag.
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
The narrative cites what sources say, for example *Riding news: "Official Trump Memecoin Jumps 40%, Outpacing Bitcoin" (The Defiant, 31h ago)*. Telegram shows the badge in the first line (`✅ Confirmed by Google News (The Defiant)` when confirmed) with the source links as buttons. Every card has a **Confirmed** badge and there is a **Confirmed** chip, and **an unconfirmed (or unchecked) coin can never be HIGH conviction unless its story is Strong**. Only the best-scoring coins are checked each scan (`SOURCES_MAX_PER_SCAN`, default 10); `SOURCES_ENABLED=false` switches the layer off.
Honest expectation: a brand-new memecoin rarely has press. Most coins will be UNCONFIRMED or PARTIAL (a DexScreener profile), and that is the point: the badge tells you when a story is on-chain only.

## Thesis for every coin
The detail panel condenses the **Thesis** into *Why it could run / Risks / When to get out* (the card keeps a conviction badge; `--explain`, the markdown report and the JSON output include it as `thesis`).
It is deterministic: templates over real fields only. Where a field is missing, the thesis says it is missing.
- **Theme context**: the coin's one primary theme with the evidence that put it there (name words, CoinGecko categories), its **rank** among the themes, score and **velocity** (RISING / STEADY / COOLING / NEW vs 30 minutes ago, shown only when real history exists), plus **sibling tokens** in that theme (JSON: `theme_context`).
- **Bull case**: narrative heat, stage, volume acceleration, buy pressure, holder spread, liquidity, score momentum, GeckoTerminal trust score, disabled mint/freeze authority. A factor only appears when its number clears a stated threshold.
- **Bear case / risks**: every risk flag, holder concentration (or "unknown"), mint/freeze status, overextension, thin liquidity, cooling theme, no siblings in the theme, very young pool, no website/socials.
- **What would confirm it / invalidate it**: concrete thresholds anchored to today's numbers (for example liquidity holding above 80% of today's level, or dropping below 60%, 15-minute volume vs its 1-hour pace, buy share, the theme turning COOLING, score under 40). These are Tailwind rules of thumb, not predictions.
- **Conviction** (HIGH / MEDIUM / LOW / AVOID): from the score (60+ / 45-59 / under 45), minus one step for severe flags (mint or freeze authority, holder concentration, whale, low liquidity, sell pressure, dev holding) and one more for 3+ severe flags or an already-extended move. It is capped at MEDIUM when holder concentration is unknown **or when the coin has no off-chain confirmation (UNCONFIRMED / UNKNOWN)**, and forced to AVOID for a honeypot, a dumping price or a FADING stage. The basis is printed next to the label.

## Social alerts (optional, off by default)
`scanner/alerts.py` can push signals to linked socials so a channel tells a story over time. **Telegram is the primary, richest channel**; Discord, a generic JSON webhook and X are secondary opt-in channels.
Everything is configured by environment variable *names* listed in `.env.example` (values live only in your own untracked `.env` / environment).

- **Safe by default.** `ALERTS_ENABLED=false`; and when enabled, `ALERTS_DRY_RUN=true`: alerts are rendered, stored in SQLite, logged and shown in the dashboard **Alerts preview**, and **nothing is sent**. A real send needs `ALERTS_ENABLED=true`, `ALERTS_DRY_RUN=false`, the channel's enable flag and its credentials. Secrets are never logged, stored or rendered (errors log the channel and HTTP status only).
- **Triggers** (all configurable): a coin crossing `ALERTS_MIN_SCORE` (default 60, never for AVOID / EXTENDED / FADING), a **conviction upgrade** to `ALERTS_MIN_CONVICTION`, a **theme turning RISING**, and **follow-ups** on a flagged coin: when its thesis is **invalidated** (liquidity under 60% of the level at alert, DUMPING, HONEYPOT, score under 40) or **confirmed** (30+ min later: liquidity held at 80%+, buys over 50%, score within 10 points, theme not cooling). Follow-ups are sent as a **threaded reply** to the original Telegram message.
  Per-token cooldown (`ALERTS_COOLDOWN_MIN`), per-theme cooldown, dedupe and an hourly rate limit (`ALERTS_MAX_PER_HOUR`) are kept in SQLite.
- **Telegram** (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`): **short and scannable, about 9 lines**: ticker + plain conviction + confirmed badge, a one-line coin story, three numbers (1h price, liquidity, holders), one risk, the exit level, and the **full contract address in a `<code>` tag (tap to copy)**. Inline buttons **Chart / Jupiter quote / Dashboard** (plus up to 2 source links such as `📰 Reuters`); the full detail sits behind the Dashboard button (Telegram rejects non-https buttons, so set `ALERTS_DASHBOARD_URL` to a public https URL for it to appear in live sends). Theme alerts are just as short: *"Tech / AI is heating up"*, two coins to watch, their CAs.
- **X** (`ALERTS_X_ENABLED=false` by default; your own OAuth 1.0a keys `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_TOKEN_SECRET`, signed with the stdlib): at most 280 characters, lowercase, short lines, no hashtags or emoji, full CA on its own line.
- **Discord** (`DISCORD_WEBHOOK_URL`) and **generic webhook** (`ALERTS_WEBHOOK_URL`, JSON POST with the full structured alert) use the same content.
- `python3 scan.py --test-alert telegram|discord|webhook|x|all` renders one sample for the current top signal (and only sends if you turned dry-run off and set credentials). `scripts/watch_start.sh` runs the watcher with alerts in dry-run.

Example (Telegram, dry-run, real data from the live scan):
```
🟡 S-CLAUDIA · Watch · ◐ Partial
Claudia is a viral AI star · up 76% in the last hour

+76% 1h · $95.2K liquidity · 5,545 holders
⚠️ Risk: Already pumped (+76% in an hour). Late buyers carry the most risk.
🚪 Exit: Liquidity falls below $57.1K

BWabxsjy6CuB27AQ5F877XXnZjb2q6fwttMhezWjpump
Not financial advice. Paper trade first. Data by CoinGecko API.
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
`categories.py`, `store.py` SQLite history, `dashboard_data.py`, `paper.py` ledger, `jupiter.py`, `backtest.py`, `explain.py`, `thesis.py` thesis + theme context, `coinstory.py` coin narrative, `confirm.py` news / social confirmation, `plain.py` plain-English labels, one-line story and detail sections, `themes.py`, `alerts.py`, rotation in `dashboard_data.py`) · `tests/` · `samples/` real output · `docs/screenshots/` · `PLAN.md` build plan.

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

## Track record and paper trading (no real money)

**Auto track record.** Every coin that clears the alert bar (Watch or Strong, score 60+, not already pumped, a story found, a known price and market cap) is paper-traded automatically,
one call per coin, entered at the scan price and market cap of that moment (`scanner/track.py`, table `auto_calls`). The exits are fixed in advance: **+50%** (the level every alert's
"Confirms" line points at), **kill** (liquidity under 60% of entry, price -40%, a DUMPING or HONEYPOT flag), a **24 hour** time stop, and a coin that left the scans is priced from CoinGecko
(and closed at the last price seen after 3 hours without one). Exits use the first scan that shows the trigger, so a fast move can overshoot. Results are net of an assumed 1% cost.
The public **Track record** panel (`GET /api/track`) shows win rate, average return, best and worst call, and every closed and open call with entry, exit, return and reason.

**Free-plan limitation.** Render's free plan wipes the database on each deploy. Calls are restored from `seed/track_seed.json`, which `scripts/export_track_seed.py` replays from the box's own scan
history (every Watch / Strong alert, marked through the stored scans, with CoinGecko 5-minute candles for coins that left the scans). Calls made live after a deploy accumulate until the next deploy.
Older alerts did not store a market cap, so their rows show the price instead. Re-run the export before a deploy to carry the live history forward.

**Try it (per-browser portfolio).** No login. Every coin has *Paper trade this coin* ($50 / $100 / $250 / custom) on a $1,000 pretend balance kept in this browser's localStorage (`tw_paper_v1`).
P&L is marked to the latest scan price (`GET /api/prices`, no CoinGecko call per visitor), a 0.5% cost each way is deducted, positions can be sold, the portfolio can be reset, and
"Share read-only link" encodes the positions in the URL hash (nothing is stored on the server). No wallet connection, no signing, no real trades.

**Telegram tie-in.** When a call closes, the alert engine replies to the original alert with `followup_paper` (for example "+42% since alert", the reason and the entry / exit market cap). Alerts stay dry-run until `TELEGRAM_BOT_TOKEN` and `TELEGRAM_LIVE=1` are set.

