"""Free narrative sources (no keys, no logins), all optional and cached:

  Google Trends   the public 'daily search trends' RSS (trends.google.com/trending/rss) for a few countries. A term that appears in a trending search or in
                  the news headlines under it is 'rising'. (The interest-over-time endpoint answers 429 without a browser session, so it is not used.)
  Telegram        t.me/s/<channel>: the public web preview of a curated list of public Solana call / alpha channels. A coin is 'mentioned' when its contract
                  address (strong) or its $TICKER (weaker, needs 2 channels) is in the latest posts of a channel.
  Crypto press    RSS of CoinDesk, Cointelegraph, Decrypt and The Block. A headline that names a coin confirms it; a headline that names a meta keyword
                  confirms the meta.
  pump.fun        the public frontend list of coins that are live-streaming right now (frontend-api-v3.pump.fun/coins/currently-live). pump.fun's
                  king-of-the-hill and reply-count endpoints are not public (404 / 403), so they are not used.

Everything is read through the store's source_cache (Trends 6 h; press and Telegram pages 1 h; pump.fun 30 min) and one throttled request per host at a
time. A failing source is remembered for 20 minutes and reported in STATE['status']; it never raises. refresh(store, fetch=False) only reads the cache, so a
dashboard request never waits on the network."""
from __future__ import annotations
import re, html, xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from . import confirm

BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

# Public Solana call / alpha channels with a web preview and recent posts (checked 2026-12-03). A mention is attention, not an endorsement:
# many call channels are paid shills, which is why the narrative says 'mentioned', never 'recommended'.
CHANNELS = ["michelleshills", "blindapee", "cto_radar", "cto_scanner", "smokersclub420415", "casgems", "alphax100callers", "axe_calls", "spacemancallzsolana",
            "redbullcallz", "shark_apes_call", "Solana_Pumpfun_calls", "defisolanacalls", "batman_gem", "badbarbiesbasement", "pikachucallsgirls"]
FEEDS = [("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"), ("Cointelegraph", "https://cointelegraph.com/rss"),
         ("Decrypt", "https://decrypt.co/feed"), ("The Block", "https://www.theblock.co/rss.xml")]
TREND_GEOS = ("US", "GB", "CA", "AU", "IN", "NG")
PUMP_LIVE = "https://frontend-api-v3.pump.fun/coins/currently-live?limit=100&offset=0&includeNsfw=false"
TTL = {"trends": 6 * 3600, "feeds": 3600, "tg": 3600, "pump": 1800, "fail": 1200}
MAX_FEED_AGE_DAYS = 7
confirm.GAP.update({"t.me": 1.0, "trends.google.com": 1.0, "www.coindesk.com": 0.5, "cointelegraph.com": 0.5, "decrypt.co": 0.5, "www.theblock.co": 0.5,
                    "frontend-api-v3.pump.fun": 0.5})

# in-memory view of the cache; the dashboard and the scan read it, refresh() fills it
STATE: dict = {"trends": [], "feeds": [], "tg": {}, "pump": {}, "status": {}}

_TRNS = "{https://trends.google.com/trending/rss}"


def _get(url: str) -> tuple[int, str]:
    return confirm._http_get(url, {"User-Agent": BROWSER_UA, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"}, 12.0)


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


# ---- parsers (pure) ---------------------------------------------------------------------------------------------------
def parse_trends(body: str, geo: str) -> list[dict]:
    root = ET.fromstring(body)
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        news = [(n.findtext(_TRNS + "news_item_title") or "").strip() for n in it.findall(_TRNS + "news_item")]
        out.append({"title": title, "traffic": (it.findtext(_TRNS + "approx_traffic") or "").strip() or None, "news": [n for n in news if n][:4], "geo": geo})
    return out


def parse_feed(body: str, publisher: str, now: datetime) -> list[dict]:
    root = ET.fromstring(body)
    out = []
    for it in root.iter("item"):
        try:
            ts = parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc)
        except Exception:
            continue
        if now - ts > timedelta(days=MAX_FEED_AGE_DAYS):
            continue
        title = _text(it.findtext("title"))
        if title:
            out.append({"title": title[:220], "url": (it.findtext("link") or "").strip(), "ts": ts.isoformat(), "source": publisher, "summary": _text(it.findtext("description"))[:300]})
    return out[:60]


def parse_tg(body: str, channel: str) -> list[dict]:
    """Posts of a t.me/s/<channel> page -> [{'id', 'text', 'blob'}]; blob = the text plus every link target (a contract address often sits only in a link)."""
    out = []
    for chunk in body.split("tgme_widget_message_wrap")[1:]:
        m = re.search(r'data-post="([^"]+)"', chunk)
        t = re.search(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', chunk, re.S)
        if not m or not t:
            continue
        hrefs = " ".join(html.unescape(h) for h in re.findall(r'href="([^"]+)"', t.group(1)))
        text = _text(t.group(1))
        out.append({"id": m.group(1), "text": text[:300], "blob": (text + " " + hrefs)[:1500]})
    return out


def parse_pump_live(body_json) -> dict:
    out = {}
    for x in body_json if isinstance(body_json, list) else []:
        if isinstance(x, dict) and x.get("mint") and x.get("is_currently_live"):
            out[x["mint"]] = {"symbol": x.get("symbol"), "name": x.get("name"), "participants": x.get("num_participants"),
                              "vol_h1": x.get("volume_1h_usd"), "title": (x.get("livestream_title") or "")[:80] or None}
    return out


# ---- cache + refresh ---------------------------------------------------------------------------------------------------
def _cached(store, name: str, key: str, ttl: float, fetch: bool, fn):
    """fn() -> value or raises. Returns (value | None, status string). A failure is cached for TTL['fail'] so a blocked host is not hammered."""
    hit = store.src_get("sig:" + key, ttl)
    if hit is not None:
        return hit.get("v"), None
    f = store.src_get("sigfail:" + key, TTL["fail"])
    if f is not None:
        return None, f.get("why")
    if not fetch:
        return None, "not fetched yet"
    try:
        v = fn()
    except Exception as e:
        why = getattr(e, "why", None) or type(e).__name__
        store.src_put("sigfail:" + key, {"why": why})
        return None, why
    store.src_put("sig:" + key, {"v": v})
    return v, None


class _Fail(Exception):
    def __init__(self, why):
        super().__init__(why)
        self.why = why


def _body(url: str) -> str:
    st, body = _get(url)
    if st != 200 or not body:
        raise _Fail(f"HTTP {st}" if st else "unreachable")
    return body


def refresh(store, fetch: bool = True, now: datetime | None = None, channels=None, feeds=None, geos=None) -> dict:
    """Load every source into STATE (network only when fetch=True and the cache is stale). -> STATE['status'] {source: {'ok', 'n', 'why'}}."""
    now = now or datetime.now(timezone.utc)
    status = {}
    trends, whys = [], []
    for geo in geos or TREND_GEOS:
        v, why = _cached(store, "trends", f"trends:{geo}", TTL["trends"], fetch, lambda g=geo: parse_trends(_body(f"https://trends.google.com/trending/rss?geo={g}"), g))
        if v is not None:
            trends += v
        elif why:
            whys.append(why)
    status["google_trends"] = {"ok": bool(trends), "n": len(trends), "why": None if trends else (whys[0] if whys else "no data")}
    feed_items = []
    fw = []
    for pub, url in feeds or FEEDS:
        v, why = _cached(store, "feeds", f"feed:{pub}", TTL["feeds"], fetch, lambda p=pub, u=url: parse_feed(_body(u), p, now))
        if v is not None:
            feed_items += v
        elif why:
            fw.append(f"{pub}: {why}")
    status["crypto_rss"] = {"ok": bool(feed_items), "n": len(feed_items), "why": None if feed_items else (fw[0] if fw else "no data"), "failed": fw or None}
    tg, tw, n_posts = {}, [], 0
    for ch in channels or CHANNELS:
        v, why = _cached(store, "tg", f"tg:{ch}", TTL["tg"], fetch, lambda c=ch: parse_tg(_body(f"https://t.me/s/{c}"), c))
        if v is not None:
            tg[ch] = v
            n_posts += len(v)
        elif why:
            tw.append(f"{ch}: {why}")
    status["telegram"] = {"ok": bool(tg), "n": len(tg), "posts": n_posts, "why": None if tg else (tw[0] if tw else "no data"), "failed": tw or None}
    v, why = _cached(store, "pump", "pump:live", TTL["pump"], fetch, lambda: parse_pump_live(__import__("json").loads(_body(PUMP_LIVE))))
    status["pumpfun"] = {"ok": v is not None, "n": len(v or {}), "why": why, "note": "king-of-the-hill and reply counts are not public (404 / 403)"}
    STATE.update({"trends": trends, "feeds": feed_items, "tg": tg, "pump": v or {}, "status": status})
    return status


# ---- lookups (pure, read STATE) -----------------------------------------------------------------------------------------
def _word_rx(term: str):
    return re.compile(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])")


def trend_hit(term: str | None) -> dict | None:
    """The trending search (or the headline under it) that contains the term. -> {'term', 'query', 'traffic', 'geos'} or None."""
    if not term or len(term) < 4:
        return None
    rx = _word_rx(term)
    q_hits = [t for t in STATE["trends"] if rx.search(t["title"].lower())]
    hits = q_hits or [t for t in STATE["trends"] if any(rx.search(n.lower()) for n in t["news"])]     # a search that IS the term beats a headline under another search
    if not hits:
        return None
    def vol(t):
        m = re.match(r"(\d+)([KM]?)", t.get("traffic") or "")
        return int(m.group(1)) * {"": 1, "K": 1000, "M": 1_000_000}[m.group(2)] if m else 0
    best = max(hits, key=vol)
    return {"term": term, "query": best["title"], "traffic": best["traffic"], "geos": sorted({t["geo"] for t in hits}), "in_query": bool(q_hits)}


def press_hits(term: str | None, max_age_h: float = 48.0, now: datetime | None = None) -> list[dict]:
    """Press headlines of the last max_age_h hours that contain the meta keyword -> [{'source', 'title', 'url', 'ts'}] one per publisher."""
    if not term or len(term) < 4:
        return []
    rx = _word_rx(term)
    now = now or datetime.now(timezone.utc)
    out, seen = [], set()
    for it in sorted(STATE["feeds"], key=lambda x: x["ts"], reverse=True):
        try:
            if (now - datetime.fromisoformat(it["ts"])).total_seconds() > max_age_h * 3600:
                continue
        except Exception:
            continue
        if it["source"] not in seen and rx.search(it["title"].lower()):
            seen.add(it["source"])
            out.append({"source": it["source"], "title": it["title"], "url": it["url"], "ts": it["ts"]})
    return out


def tg_mentions(mint: str | None, symbol: str | None) -> dict:
    """Public channels whose latest posts contain the contract address (strong) or the $TICKER (weaker). -> {'ca': [...], 'ticker': [...], 'n', 'channels_read'}"""
    ca, tick = [], []
    rx = None
    s = (symbol or "").strip()
    if len(s) >= 3 and s.lower() not in confirm.COMMON and re.fullmatch(r"[A-Za-z0-9_]+", s) and not s.isdigit():
        rx = re.compile(rf"(?<![A-Za-z0-9_])\${re.escape(s)}(?![A-Za-z0-9_])", re.I)
    for ch, posts in STATE["tg"].items():
        if mint and any(mint in p["blob"] for p in posts):
            ca.append(ch)
        elif rx and any(rx.search(p["text"]) for p in posts):
            tick.append(ch)
    return {"ca": ca, "ticker": tick, "n": len(ca) + len(tick), "channels_read": len(STATE["tg"])}


def pump_live(mint: str | None) -> dict | None:
    return STATE["pump"].get(mint) if mint else None


def feed_matches(name, symbol, mint) -> list[dict]:
    out = []
    for it in sorted(STATE["feeds"], key=lambda x: x["ts"], reverse=True):
        why = confirm.title_matches(it["title"] + ". " + (it.get("summary") or ""), name, symbol, mint)
        if why:
            out.append({**it, "why": why})
    return out[:3]


def probe() -> dict:
    """One request per source, uncached: the reachability report served at /api/sources (run from whichever machine serves it)."""
    rep = {}
    def one(name, url, ok_fn=None):
        st, body = _get(url)
        good = st == 200 and bool(body) and (ok_fn(body) if ok_fn else True)
        rep[name] = {"ok": bool(good), "status": st or "unreachable"}
    one("google_trends_rss", "https://trends.google.com/trending/rss?geo=US", lambda b: "<item>" in b)
    for pub, url in FEEDS:
        one(f"rss_{pub.lower().replace(' ', '_')}", url, lambda b: "<item" in b)
    one("telegram_preview", f"https://t.me/s/{CHANNELS[0]}", lambda b: "tgme_widget_message" in b)
    one("pumpfun_live_list", PUMP_LIVE, lambda b: b.lstrip().startswith("["))
    one("pumpfun_coin_endpoint", "https://frontend-api-v3.pump.fun/coins/FLGt5PDhhFJHtXMbpqoDFLwVSihpb28mDtXH8Jygpump", lambda b: '"mint"' in b)
    return rep
