"""Narrative CONFIRMATION layer: does anything OFF-chain back up a coin's story?

Every source is optional, cached in SQLite, rate-limited per host and fails gracefully (a 403, a timeout or bad JSON just means
"source unavailable", never an error). Stdlib only. Nothing is invented: a match is stored with its title, publisher, URL and
timestamp exactly as the source returned them.

Providers that can CONFIRM a coin (each counts once, as one independent source):
  coingecko_trending  CoinGecko /search/trending lists the coin (matched by its CoinGecko coin id, never by ticker alone)
  coingecko_news      CoinGecko /news headline that names the coin
  google_news         Google News RSS headline that names the coin (exact $TICKER, or full name + crypto context)
  cryptopanic         CryptoPanic public posts (needs CRYPTOPANIC_TOKEN, free public access is blocked; skipped otherwise)
  dexscreener         DexScreener token profile / boosts for this exact mint (public API; boosts are PAID promotion and labelled so)
  reddit              Reddit search for the mint or $TICKER (public JSON; often blocked for servers, then skipped)
  x                   X API v2 recent search for the mint or $TICKER, only when X_BEARER_TOKEN is set (OFF by default)
Context only (shown, but they do NOT count toward CONFIRMED because they are not about this coin):
  on-chain trending lists (CoinGecko onchain trending_pools), CoinGecko trending categories of the same theme,
  Google News headlines about the concept the name literally references.

Status: CONFIRMED = 2+ independent providers matched, PARTIAL = 1, UNCONFIRMED = sources answered but none matched (on-chain only),
UNKNOWN = no source could be reached."""
from __future__ import annotations
import json, os, re, time, urllib.parse, urllib.request, urllib.error, xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from .themes import category_theme

UA = "Mozilla/5.0 (compatible; tailwind-scanner/1.0; hackathon project; +https://github.com/73lv/tailwind-scanner)"
PROVIDERS = ["coingecko_trending", "coingecko_news", "google_news", "crypto_rss", "x_watch", "pumpfun", "cryptopanic", "dexscreener", "reddit", "x", "narrative_watch"]
CHEAP = ("crypto_rss", "x_watch", "pumpfun")          # shared cached pages / one watchlist refresh: cheap to run on every top candidate
SIG_V = 2                                              # bump when a provider is added: older stored checks are then redone
PROVIDER_LABEL = {"coingecko_trending": "CoinGecko trending", "coingecko_news": "CoinGecko news", "google_news": "Google News",
                  "cryptopanic": "CryptoPanic", "crypto_rss": "Crypto press", "x_watch": "X watchlist", "pumpfun": "pump.fun live", "dexscreener": "DexScreener", "reddit": "Reddit", "x": "X", "narrative_watch": "Narrative watch"}
GAP = {"news.google.com": 1.2, "api.dexscreener.com": 0.3, "www.reddit.com": 2.0, "cryptopanic.com": 1.0, "api.x.com": 1.0,
       "pro-api.coingecko.com": 0.2, "api.coingecko.com": 1.0}
TTL = {"coin": 45 * 60, "lists": 10 * 60, "fail": 30 * 60}
NEWS_MAX_AGE_DAYS = 7

CRYPTO_CTX = re.compile(r"\b(crypto|cryptocurrency|coin|coins|token|tokens|solana|sol|memecoin|meme coin|meme coins|pump\.fun|pumpfun|dex|airdrop|presale|defi|nft|blockchain|onchain|on-chain)\b", re.I)
COMMON = set("""ai one god gold moon star sun top win big best love life hope time home game play fun cool king queen boss hero dream magic
 cat dog bear bull pig fish frog duck bird wolf fox lion tiger panda monkey ape rat bot app net web data code open free real true new old
 first last next prime alpha beta omega delta sigma nova apex zero max mini mega super ultra meme coin token sol usd eth btc dollar money cash
 gem rocket pump dump rug safe fire ice water earth wind sky sea blue red green black white pink gold silver""".split())


# ---- HTTP (module-level so tests can replace it) -----------------------------------------------------------------------
_last: dict[str, float] = {}


def _throttle(host: str) -> None:
    gap = GAP.get(host, 1.0)
    wait = _last.get(host, 0) + gap - time.time()
    if wait > 0:
        time.sleep(wait)
    _last[host] = time.time()


def _http_get(url: str, headers: dict | None = None, timeout: float = 10.0) -> tuple[int, str]:
    """-> (status, body). Network errors return (0, ""). Never logs the URL (it may carry a key)."""
    _throttle(urllib.parse.urlparse(url).netloc)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, application/xml, text/xml, */*", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception:
        return 0, ""


# ---- matching ---------------------------------------------------------------------------------------------------------
def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9$ ]+", " ", (s or "").lower())).strip()


def title_matches(text: str, name: str | None, symbol: str | None, mint: str | None = None) -> str | None:
    """Return WHY the text is about this coin, or None. Conservative on purpose: common words never match alone.
    - the contract address itself (exact)
    - an exact cashtag $TICKER
    - the full project name as a phrase PLUS a crypto word in the same text (names under 5 letters or common words need the cashtag)
    - a plain ticker of 4+ letters, upper-case in the text, not a common word, PLUS a crypto word"""
    if not text:
        return None
    if mint and mint in text:
        return "contract address"
    sym = (symbol or "").strip()
    if sym.isdigit():                                       # '2027' is a year, not a ticker: only the contract address can match it
        return None
    if sym and re.search(rf"(?<![A-Za-z0-9])\${re.escape(sym)}(?![A-Za-z0-9])", text, re.I):
        return f"cashtag ${sym}"
    ctx = bool(CRYPTO_CTX.search(text))
    nm = _norm(name or "")
    if nm and ctx and (len(nm) >= 5 or " " in nm) and nm not in COMMON and re.search(rf"(?<![a-z0-9]){re.escape(nm)}(?![a-z0-9])", _norm(text)):
        return f"name “{name}” + crypto context"
    if sym and ctx and len(sym) >= 4 and sym.lower() not in COMMON and re.search(rf"(?<![A-Za-z0-9]){re.escape(sym.upper())}(?![A-Za-z0-9])", text):
        return f"ticker {sym.upper()} + crypto context"
    return None


def _ago(ts_iso: str | None, now: datetime) -> str:
    try:
        d = now - datetime.fromisoformat(ts_iso.replace("Z", "+00:00"))
    except Exception:
        return ""
    s = d.total_seconds()
    return "just now" if s < 90 else f"{int(s // 60)}m ago" if s < 5400 else f"{s / 3600:.0f}h ago" if s < 172800 else f"{s / 86400:.0f}d ago"


# ---- the engine -------------------------------------------------------------------------------------------------------
class Sources:
    def __init__(self, store=None, client=None, env=None, now: datetime | None = None, log=lambda *_: None):
        self.store, self.client, self.log = store, client, log
        self.env = env if env is not None else os.environ
        self.now = now or datetime.now(timezone.utc)
        self._mem: dict[str, tuple[float, object]] = {}
        self.failed: dict[str, str] = {}

    # -- cache (SQLite when a store is given, else memory) -----------------------------------------------------------
    def _cget(self, key, ttl):
        if self.store is not None:
            return self.store.src_get(key, ttl)
        h = self._mem.get(key)
        return h[1] if h and time.time() - h[0] < ttl else None

    def _cput(self, key, val):
        if self.store is not None:
            self.store.src_put(key, val)
        else:
            self._mem[key] = (time.time(), val)

    def _fetch(self, provider: str, key: str, url: str, headers=None, ttl=None, parse="json"):
        """Cached GET. Returns parsed data, or None when the source is unavailable (and remembers that for 30 min)."""
        hit = self._cget(key, ttl or TTL["lists"])
        if hit is not None:
            if isinstance(hit, dict) and hit.get("_fail"):
                self.failed.setdefault(provider, hit["_fail"])
                return None
            return hit["d"]
        if self._cget("fail:" + provider, TTL["fail"]) and not key.startswith("fail:"):
            f = self._cget("fail:" + provider, TTL["fail"])
            self.failed.setdefault(provider, f["_fail"])
            return None
        status, body = _http_get(url, headers)
        if status != 200 or not body:
            why = f"HTTP {status}" if status else "unreachable"
            self.failed.setdefault(provider, why)
            if status in (401, 403, 429) or status == 0:
                self._cput("fail:" + provider, {"_fail": why})
            return None
        try:
            data = json.loads(body) if parse == "json" else body
        except Exception:
            self.failed.setdefault(provider, "bad response")
            return None
        self._cput(key, {"d": data})
        return data

    # -- providers: each returns (list of matches, answered: bool) ---------------------------------------------------------
    def _m(self, provider, kind, title, url, ts, source, why, paid=False):
        return {"provider": provider, "label": PROVIDER_LABEL[provider], "kind": kind, "title": (title or "").strip()[:200], "url": url,
                "ts": ts, "source": source or PROVIDER_LABEL[provider], "why": why, "paid": paid, "ago": _ago(ts, self.now)}

    def cg_headers(self):
        k = (self.env.get("COINGECKO_API_KEY") or "").strip()
        if not k:
            return None, None
        pro = getattr(self.client, "mode", "coingecko-pro") == "coingecko-pro"
        return ("https://pro-api.coingecko.com/api/v3" if pro else "https://api.coingecko.com/api/v3"), \
               ({"x-cg-pro-api-key": k} if pro else {"x-cg-demo-api-key": k})

    def coingecko_trending(self, c):
        base, hdr = self.cg_headers()
        if not base:
            self.failed["coingecko_trending"] = "no CoinGecko key"
            return [], False
        d = self._fetch("coingecko_trending", "cg:trending", f"{base}/search/trending", hdr)
        if not isinstance(d, dict):
            return [], False
        out = []
        cid = c.get("coingecko_coin_id")
        for it in d.get("coins") or []:
            x = it.get("item") or {}
            if cid and x.get("id") == cid:           # exact coin id from CoinGecko token info; ticker alone could be a copycat
                out.append(self._m("coingecko_trending", "trending", f"{x.get('name')} is on CoinGecko's trending coins list (rank #{x.get('score', 0) + 1})",
                                   f"https://www.coingecko.com/en/coins/{cid}", self.now.isoformat(), "CoinGecko", "coin id match"))
        return out, True

    def coingecko_news(self, c):
        base, hdr = self.cg_headers()
        if not base:
            self.failed["coingecko_news"] = "no CoinGecko key"
            return [], False
        items, ok = [], False
        for page in (1, 2):
            d = self._fetch("coingecko_news", f"cg:news:{page}", f"{base}/news?page={page}", hdr, ttl=15 * 60)
            if isinstance(d, list):
                ok = True
                items += d
        out = []
        cid = c.get("coingecko_coin_id")
        for a in items:
            why = "related coin id" if cid and cid in (a.get("related_coin_ids") or []) else title_matches(a.get("title"), c.get("name"), c.get("symbol"), c.get("token"))
            if why:
                out.append(self._m("coingecko_news", "news", a.get("title"), a.get("url"), a.get("posted_at"), a.get("source_name"), why))
        return out[:3], ok

    def _rss(self, query: str):
        q = urllib.parse.quote_plus(query)
        body = self._fetch("google_news", f"gn:{query}", f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en", ttl=TTL["coin"], parse="text")
        if body is None:
            return None
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            self.failed.setdefault("google_news", "bad response")
            return None
        items = []
        for it in root.iter("item"):
            src = it.find("source")
            try:
                ts = parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc)
            except Exception:
                continue
            if self.now - ts > timedelta(days=NEWS_MAX_AGE_DAYS):
                continue
            title = it.findtext("title") or ""
            pub = src.text if src is not None else None
            if pub and title.endswith(" - " + pub):
                title = title[:-(len(pub) + 3)]
            items.append({"title": title, "url": it.findtext("link"), "ts": ts.isoformat(), "source": pub})
        return items

    def google_news(self, c):
        name, sym = (c.get("name") or "").strip(), (c.get("symbol") or "").strip()
        queries = []
        if name:
            queries.append(f'"{name}" (solana OR memecoin OR crypto)')
        if len(sym) >= 3 and _norm(sym) != _norm(name):
            queries.append(f'"${sym}" (solana OR memecoin OR crypto)')
        out, ok, seen = [], False, set()
        for q in queries:
            items = self._rss(q)
            if items is None:
                continue
            ok = True
            for a in items:
                why = title_matches(a["title"], name, sym, c.get("token"))
                if why and a["url"] not in seen:
                    seen.add(a["url"])
                    out.append(self._m("google_news", "news", a["title"], a["url"], a["ts"], a["source"], why))
        out.sort(key=lambda m: m["ts"], reverse=True)
        return out[:3], ok

    def concept_news(self, c):
        """Headlines about the real-world concept a name literally references (context only, never counted)."""
        q = c.get("concept_query")
        if not q:
            return []
        items = self._rss(q)
        out = []
        for a in items or []:
            if re.search(rf"\b{re.escape(c.get('concept_word') or '')}", a["title"], re.I):
                out.append(self._m("google_news", "concept", a["title"], a["url"], a["ts"], a["source"], f"concept “{c.get('concept_word')}” (not about this coin)"))
        return out[:2]

    # -- free narrative sources (scanner/signals.py): read from the cached shared pages, no per-coin request -------------------
    def _sig(self, which: str):
        from . import signals
        st = (signals.STATE.get("status") or {}).get({"crypto_rss": "crypto_rss", "pumpfun": "pumpfun"}[which]) or {}
        if not st.get("ok"):
            self.failed[which] = st.get("why") or "not loaded"
            return signals, False
        return signals, True

    def crypto_rss(self, c):
        sg, ok = self._sig("crypto_rss")
        if not ok:
            return [], False
        return [self._m("crypto_rss", "news", it["title"], it["url"], it["ts"], it["source"], it["why"]) for it in sg.feed_matches(c.get("name"), c.get("symbol"), c.get("token"))], True

    def x_watch(self, c):
        """Posts from the curated X account list (scanner/xwatch.py). Cached at the scan level; no per-coin request."""
        from . import xwatch
        st = xwatch.STATE.get("status") or {}
        if st.get("why") == "needs X API key" or st.get("line") == xwatch.NEEDS_KEY:
            return [], None
        if not st.get("ok") and not xwatch.STATE.get("posts"):
            self.failed["x_watch"] = st.get("why") or "not loaded"
            return [], False
        data = xwatch.for_coin(c, now=self.now)
        out = []
        for kind in ("mentions", "catalysts"):
            for p in data.get(kind) or []:
                m = self._m("x_watch", p.get("kind") or kind.rstrip("s"), p.get("text") or p.get("title"), p.get("url"),
                            p.get("created_at") or p.get("ts"), p.get("source") or p.get("label"), p.get("why") or kind.rstrip("s"))
                m.update({"handle": p.get("handle"), "text": p.get("text"), "likes": p.get("likes"), "views": p.get("views"),
                          "created_at": p.get("created_at") or p.get("ts"), "x_kind": p.get("kind")})
                out.append(m)
        self._x_watch = data
        return out, True

    def pumpfun(self, c):
        sg, ok = self._sig("pumpfun")
        if not ok:
            return [], False
        x = sg.pump_live(c.get("token"))
        if not x:
            return [], True
        return [self._m("pumpfun", "attention", "Live-streaming on pump.fun" + (f" with {x['participants']} watching" if x.get("participants") else ""), f"https://pump.fun/coin/{c['token']}",
                        self.now.isoformat(), "pump.fun", "exact mint")], True

    def cryptopanic(self, c):
        tok = (self.env.get("CRYPTOPANIC_TOKEN") or "").strip()
        url = "https://cryptopanic.com/api/free/v1/posts/?public=true" + (f"&auth_token={urllib.parse.quote(tok)}" if tok else "")
        d = self._fetch("cryptopanic", "cp:posts", url, ttl=TTL["lists"])
        if not isinstance(d, dict):
            if "cryptopanic" in self.failed and not tok:
                self.failed["cryptopanic"] += " (needs CRYPTOPANIC_TOKEN)"
            return [], False
        out = []
        for p in d.get("results") or []:
            why = title_matches(p.get("title"), c.get("name"), c.get("symbol"), c.get("token"))
            if why:
                out.append(self._m("cryptopanic", "news", p.get("title"), p.get("url") or p.get("source", {}).get("url"), p.get("published_at"),
                                   (p.get("source") or {}).get("title"), why))
        return out[:2], True

    def dexscreener(self, c):
        mint = c.get("token")
        out, ok = [], False
        lists = {}
        for k, path in (("profile", "token-profiles/latest/v1"), ("boost", "token-boosts/latest/v1"), ("boost_top", "token-boosts/top/v1")):
            d = self._fetch("dexscreener", f"dx:{k}", f"https://api.dexscreener.com/{path}")
            if isinstance(d, list):
                ok = True
                lists[k] = [x for x in d if x.get("chainId") == "solana" and x.get("tokenAddress") == mint]
        pairs = self._fetch("dexscreener", f"dx:tok:{mint}", f"https://api.dexscreener.com/tokens/v1/solana/{urllib.parse.quote(mint)}", ttl=TTL["coin"])
        if isinstance(pairs, list):
            ok = True
        info = next((p.get("info") for p in (pairs or []) if p.get("info")), None) if isinstance(pairs, list) else None
        purl = next((p.get("url") for p in (pairs or []) if p.get("url")), f"https://dexscreener.com/solana/{mint}") if isinstance(pairs, list) else f"https://dexscreener.com/solana/{mint}"
        socials = [s.get("type") for s in (info or {}).get("socials", [])] + (["website"] if (info or {}).get("websites") else [])
        if lists.get("profile") or socials:
            have = ", ".join(sorted(set(socials))) or "profile"
            out.append(self._m("dexscreener", "profile", f"DexScreener profile on file ({have})", purl, self.now.isoformat(), "DexScreener", "exact mint"))
        boosts = (next((p.get("boosts") for p in (pairs or []) if p.get("boosts")), None) or {}).get("active") if isinstance(pairs, list) else None
        if lists.get("boost") or lists.get("boost_top") or boosts:
            n = boosts or max([x.get("totalAmount") or 0 for x in lists.get("boost", []) + lists.get("boost_top", [])] or [0])
            out.append(self._m("dexscreener", "boost", f"DexScreener boost active ({n} boosts: PAID promotion, not organic)", purl, self.now.isoformat(), "DexScreener", "exact mint", paid=True))
        return out, ok

    def reddit(self, c):
        out, ok = [], False
        for q in (c.get("token"), f'"${c.get("symbol")}" solana' if c.get("symbol") else None):
            if not q:
                continue
            d = self._fetch("reddit", f"rd:{q}", f"https://www.reddit.com/search.json?q={urllib.parse.quote_plus(q)}&sort=new&limit=5", ttl=TTL["coin"])
            if not isinstance(d, dict):
                continue
            ok = True
            for ch in (d.get("data") or {}).get("children") or []:
                p = ch.get("data") or {}
                why = title_matches(f"{p.get('title', '')} {p.get('selftext', '')[:400]}", c.get("name"), c.get("symbol"), c.get("token"))
                if why:
                    ts = datetime.fromtimestamp(p.get("created_utc", 0), timezone.utc).isoformat()
                    out.append(self._m("reddit", "post", p.get("title"), "https://www.reddit.com" + (p.get("permalink") or ""), ts, f"r/{p.get('subreddit')}", why))
        return out[:2], ok

    def x_search(self, c):
        tok = (self.env.get("X_BEARER_TOKEN") or "").strip()
        if not tok:
            return [], None                                   # off by default: not "failed", simply not configured
        sym = c.get("symbol") or ""
        q = f'("{c.get("token")}"' + (f" OR ${sym} solana" if sym and re.fullmatch(r"[A-Za-z0-9_]{2,15}", sym) else "") + ") -is:retweet"
        d = self._fetch("x", f"x:{q}", "https://api.x.com/2/tweets/search/recent?max_results=10&tweet.fields=created_at&query=" + urllib.parse.quote(q),
                        {"Authorization": f"Bearer {tok}"}, ttl=TTL["coin"])
        if not isinstance(d, dict):
            return [], False
        out = []
        for t in d.get("data") or []:
            why = title_matches(t.get("text"), c.get("name"), c.get("symbol"), c.get("token"))
            if why:
                out.append(self._m("x", "post", t.get("text", "")[:140], f"https://x.com/i/web/status/{t.get('id')}", t.get("created_at"), "X", why))
        return out[:2], True

    # -- orchestration -----------------------------------------------------------------------------------------------------
    def check(self, c: dict, cheap: bool = False) -> dict:
        """c: token, symbol, name, theme, coingecko_coin_id, sources (onchain list names), concept_query/concept_word (optional).
        -> confirmation dict (see module docstring)."""
        self.failed = {}
        self._x_watch = None
        matches, answered, skipped = [], [], {}
        for prov, fn in (("coingecko_trending", self.coingecko_trending), ("coingecko_news", self.coingecko_news), ("google_news", self.google_news),
                         ("crypto_rss", self.crypto_rss), ("x_watch", self.x_watch), ("pumpfun", self.pumpfun),
                         ("cryptopanic", self.cryptopanic), ("dexscreener", self.dexscreener), ("reddit", self.reddit), ("x", self.x_search)):
            if cheap and prov not in CHEAP:
                continue
            try:
                found, ok = fn(c)
            except Exception as e:                            # a source must never break a scan
                self.failed[prov] = type(e).__name__
                continue
            if ok is None:
                skipped[prov] = "not configured"
            elif ok:
                answered.append(prov)
            matches += found
        providers = sorted({m["provider"] for m in matches}, key=PROVIDERS.index)
        n = len(providers)
        status = "CONFIRMED" if n >= 2 else "PARTIAL" if n == 1 else "UNCONFIRMED" if answered else "UNKNOWN"
        ctx = []
        if not cheap:
            try:
                ctx += self.concept_news(c)
            except Exception:
                pass
            ctx += self.theme_trending_categories(c)
        src = c.get("sources") or []
        onchain = {"trending": sorted({s.split("_", 1)[1] for s in src if s.startswith("trending_")}, key=lambda w: ["5m", "1h", "6h", "24h"].index(w) if w in ("5m", "1h", "6h", "24h") else 9),
                   "new_pool": any(s.startswith("new_p") for s in src), "categories": [s[4:] for s in src if s.startswith("cat:")]}
        from . import xwatch as _xw
        xw = getattr(self, "_x_watch", None)
        if xw is None:
            try:
                xw = _xw.for_coin(c, now=self.now)
            except Exception:
                xw = {"mentions": [], "catalysts": []}
        self._x_watch = None
        return {"status": status, "count": n, "providers": providers, "sources": matches, "context": ctx, "onchain": onchain,
                "answered": answered, "failed": dict(self.failed), "skipped": skipped, "checked_at": self.now.isoformat(), "sig_v": SIG_V,
                "x_watch": xw}

    def theme_trending_categories(self, c):
        d = self._cget("cg:trending", TTL["lists"])
        if not isinstance(d, dict) or not c.get("theme"):
            return []
        out = []
        for cat in (d.get("d") or {}).get("categories") or []:
            if category_theme(None, cat.get("name")) == c["theme"]:
                out.append(self._m("coingecko_trending", "theme", f"CoinGecko trending category: {cat.get('name')} (same theme as this coin; not about this coin)",
                                   f"https://www.coingecko.com/en/categories/{cat.get('slug') or ''}".rstrip("/"), self.now.isoformat(), "CoinGecko", "theme trending"))
        return out[:2]


def recount(res: dict) -> dict:
    """Recompute providers / count / status from res['sources'] and res['answered'] (after cheap providers were merged into an older check)."""
    providers = sorted({m["provider"] for m in res.get("sources") or [] if m.get("provider")}, key=PROVIDERS.index)
    n = len(providers)
    res["providers"], res["count"] = providers, n
    res["status"] = "CONFIRMED" if n >= 2 else "PARTIAL" if n == 1 else "UNCONFIRMED" if res.get("answered") else "UNKNOWN"
    return res


def merge_cheap(old: dict | None, cheap: dict) -> dict:
    """Replace the cheap providers' matches of an older full check with this scan's (they come free from the shared pages)."""
    if not old:
        return cheap
    res = dict(old)
    res["sources"] = [m for m in old.get("sources") or [] if m.get("provider") not in CHEAP] + cheap["sources"]
    res["answered"] = sorted((set(old.get("answered") or []) - set(CHEAP)) | set(cheap["answered"]))
    res["failed"] = {**{k: v for k, v in (old.get("failed") or {}).items() if k not in CHEAP}, **{k: v for k, v in (cheap.get("failed") or {}).items() if k in CHEAP}}
    res["sig_v"], res["checked_at"] = SIG_V, cheap["checked_at"]
    if "x_watch" in cheap:
        res["x_watch"] = cheap["x_watch"]
    return recount(res)


def confirm_rows(store, client, rows: list[dict], scan_id=None, max_checks: int = 10, min_score: float = 35.0, ttl_min: float = 45, log=print, top_n: int = 40) -> dict:
    """Check the best rows of a scan. The first max_checks get every provider (cached); up to top_n get the cheap shared-page providers (X watchlist, crypto press,
    pump.fun) too, at no extra request. Sets r['confirmation'] on every row that has one (fresh or from the last stored check). Returns counters.
    Disabled with SOURCES_ENABLED=false; the free narrative sources alone with SIGNALS_ENABLED=false."""
    env = os.environ
    stats = {"checked": 0, "reused": 0, "skipped": 0, "cheap": 0}
    if env.get("SOURCES_ENABLED", "true").lower() == "false":
        return stats
    max_checks = int(env.get("SOURCES_MAX_PER_SCAN", max_checks))
    top_n = int(env.get("SOURCES_TOP_N", top_n))
    sig_on = env.get("SIGNALS_ENABLED", "true").lower() not in ("0", "false", "no", "off")
    if sig_on:
        from . import signals
        try:
            stats["signals"] = {k: (v.get("ok"), v.get("n")) for k, v in signals.refresh(store, fetch=True).items()}
            from . import xwatch
            stats["x_watch"] = xwatch.refresh(store, fetch=True)
            stats["signals"]["x_watch"] = (bool(stats["x_watch"].get("ok")), stats["x_watch"].get("n") or 0)
            sig_on = any(ok for ok, _ in stats["signals"].values())           # nothing reachable: no cheap top-ups (they would only say 'unknown')
        except Exception as e:                              # the free sources must never break a scan
            log(f"  free narrative sources unavailable: {type(e).__name__}")
    src = Sources(store, client, env)
    from .coinstory import concept_of
    done = 0
    symcount: dict[str, int] = {}
    for r in rows:
        symcount[(r.get("symbol") or "").upper()] = symcount.get((r.get("symbol") or "").upper(), 0) + 1
    for i, r in enumerate(sorted(rows, key=lambda x: -x["sig"]["score"])):
        old = store.conf_get(r["token"])
        old_fresh = store.conf_get(r["token"], max_age_min=ttl_min)
        e = r.get("enrich") or {}
        cw = concept_of(r.get("name"), r.get("symbol"), r.get("theme_evidence"))
        c = {"token": r["token"], "symbol": r["symbol"], "name": r.get("name"), "theme": r.get("theme"), "coingecko_coin_id": e.get("coingecko_coin_id"),
             "sources": r.get("sources"), "concept_query": cw["query"] if cw else None, "concept_word": cw["word"] if cw else None,
             "dup_symbol": symcount.get((r.get("symbol") or "").upper(), 0) > 1}
        full_ok = old_fresh and old_fresh.get("sig_v") == SIG_V
        if full_ok or r["sig"]["score"] < min_score or done >= max_checks:
            if old is not None:
                r["confirmation"] = old
            if full_ok:
                stats["reused"] += 1
            else:
                stats["skipped"] += 1
            if sig_on and i < top_n:                       # the cheap providers are free: refresh them on every one of the top candidates
                res = merge_cheap(old, src.check(c, cheap=True))
                store.conf_put(r["token"], scan_id, res)
                r["confirmation"] = res
                stats["cheap"] += 1
            continue
        res = src.check(c)
        store.conf_put(r["token"], scan_id, res)
        r["confirmation"] = res
        stats["checked"] += 1
        done += 1
    log(f"  confirmation: {stats['checked']} checked, {stats['reused']} reused from cache, {stats['cheap']} topped up with X watchlist / press / pump.fun" + (f", failed sources: {src.failed}" if src.failed else ""))
    return stats
