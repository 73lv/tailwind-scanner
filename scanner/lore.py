"""LORE: the coin-specific narrative and the meme-native thesis (the core of Tailwind).

Two halves.

1. EVIDENCE (collect): for each candidate coin, gather what is publicly reachable about WHAT the coin is and WHY it is moving, from
     - Jupiter token search (lite-api.jup.ag, no key): the project's X link (often the exact post the meme is about), website, dev wallet audit,
       holder change, organic-trading score, launchpad and graduation time
     - DexScreener token profile (api.dexscreener.com): website / social links, paid boost flag
     - GeckoTerminal token info (already fetched by scanner/enrich.py, passed in): description, website, X, Telegram
     - X oEmbed (publish.x.com/oembed, no key) for every cited post: the real text, the author and (from the post id) the exact time
     - the coin's website: <title> and meta description (public hosts only, size capped)
   plus, at assessment time, what scanner/confirm.py (Google News / CoinGecko news) and scanner/hints.py (the read-only narrative feed) found.
   Everything is cached per coin (LORE_TTL_H, default 6 h) and fetched for at most LORE_MAX_PER_SCAN coins per scan. None of these calls use CoinGecko credits.
   X search is not used: the app has no X credentials, so only posts that the coin itself links are read.

2. ASSESSMENT (assess): a deterministic, no-LLM reading of that evidence into
     - a narrative of 2-3 plain sentences (what it is / why now / who is driving it), every sentence quoting or citing a real source
     - a narrative STRENGTH (Strong / Emerging / Thin / No clear story) from catalyst freshness, independent sources, social presence and live-trend ties
     - a meme-native thesis: the play, why it can run (with real comparables from the same scan), what must happen next, what kills it.
   Nothing is invented. A coin with no story evidence says 'No clear story found' and is ranked down."""
from __future__ import annotations
import html, ipaddress, json, os, re, socket, threading, time, urllib.parse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from . import mcap as mc
from .themes import OTHER, VIRAL, evidence_theme
from . import vamp as vamp_mod
from . import writeup as wu_mod
from . import signals as sig_mod

UA = "Mozilla/5.0 (compatible; tailwind-scanner/1.0; hackathon project; +https://github.com/73lv/tailwind-scanner)"
VERSION = 6                       # 6: RugCheck creator history / token-2022 / holder fields for the P0 safety filter
T22 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"                       # Token-2022 program id
T22_HARD = ("permanentDelegate", "transferHook", "nonTransferable", "pausableConfig", "transferFeeConfig")
LEVELS = ["NONE", "THIN", "EMERGING", "STRONG"]
LABEL = {"STRONG": "Strong story", "EMERGING": "Emerging story", "THIN": "Thin story", "NONE": "No clear story"}
RANK_BOOST = {"STRONG": 25.0, "EMERGING": 12.0, "THIN": -3.0, "NONE": -30.0}
FRESH_H = 72                      # a cited post / headline counts as a fresh catalyst for this long
NOT_A_SITE = {"solscan.io", "pump.fun", "dexscreener.com", "geckoterminal.com", "birdeye.so", "photon-sol.tinyastro.io", "bonk.fun", "payday.direct"}
SKIP_SITE_HOSTS = ("x.com", "twitter.com", "t.me", "telegram.me", "telegram.org", "linktr.ee", "bit.ly", "t.co", "tinyurl.com", "discord.gg", "discord.com",
                   "instagram.com", "tiktok.com", "youtube.com", "youtu.be", "payday.direct", "pump.fun", "dexscreener.com", "geckoterminal.com")

# ---------------------------------------------------------------------------------------------------------- HTTP
_lock = threading.Lock()
_last: dict[str, float] = {}
GAP = {"lite-api.jup.ag": 0.15, "api.dexscreener.com": 0.25, "publish.x.com": 0.4, "publish.twitter.com": 0.2}
CALLS = {"n": 0}


def _throttle(host: str) -> None:
    with _lock:
        wait = _last.get(host, 0) + GAP.get(host, 0.3) - time.time()
        _last[host] = max(time.time(), _last.get(host, 0) + GAP.get(host, 0.3))
    if wait > 0:
        time.sleep(wait)


def _get(url: str, timeout: float = 10.0, max_bytes: int = 400_000, headers: dict | None = None) -> tuple[int, str]:
    """-> (status, body); (0, "") on network errors. Replaced in tests. Follows redirects only to https/http."""
    _throttle(urllib.parse.urlparse(url).netloc)
    with _lock:
        CALLS["n"] += 1
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/html;q=0.9, */*;q=0.5", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(max_bytes).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception:
        return 0, ""


HTTP = _get


def _public_host(host: str) -> bool:
    """True only when every address of the host is a public one (no loopback / private / link-local / metadata addresses)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlparse(newurl)
        if u.scheme not in ("http", "https") or not u.hostname or not _public_host(u.hostname):
            raise urllib.error.URLError("blocked redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_page(url: str, timeout: float = 6.0, max_bytes: int = 160_000) -> tuple[int, str]:
    """GET an untrusted website safely: http(s) only, public addresses only (also after redirects), small and time-boxed."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or not _public_host(u.hostname):
        return 0, ""
    with _lock:
        CALLS["n"] += 1
    opener = urllib.request.build_opener(_SafeRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"}), timeout=timeout) as r:
            ct = r.headers.get("Content-Type", "")
            if "html" not in ct and "xml" not in ct:
                return r.status, ""
            return r.status, r.read(max_bytes).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception:
        return 0, ""


PAGE = _fetch_page


def _json(body: str):
    try:
        return json.loads(body)
    except Exception:
        return None


# ---------------------------------------------------------------------------------------------------------- parsing helpers
def _clean(x, n: int) -> str:
    x = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(x or ""))).split())
    return (x[:n - 1].rstrip() + "…") if len(x) > n else x


def _norm_url(u: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", (u or "").strip().lower()).rstrip("/")


_TW = re.compile(r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,30})/status/(\d{8,25})", re.I)
_TW_PROFILE = re.compile(r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/@?([A-Za-z0-9_]{1,15})/?(?:\?.*)?$", re.I)


def tweet_time(status_id: str) -> datetime | None:
    """A post id carries its creation time (X snowflake id)."""
    try:
        return datetime.fromtimestamp(((int(status_id) >> 22) + 1288834974657) / 1000, timezone.utc)
    except Exception:
        return None


def parse_oembed(data: dict, url: str) -> dict | None:
    """oEmbed JSON -> {url, author, handle, text, ts}. The text is the post as published, cleaned and capped."""
    if not isinstance(data, dict) or "html" not in data:
        return None
    m = _TW.match(url)
    p = re.search(r"<p[^>]*>(.*?)</p>", data["html"], re.S)
    if not p:
        return None
    t = re.sub(r"<br\s*/?>", " ", p.group(1))
    t = re.sub(r"(?:https?://t\.co/\S+|pic\.(?:x|twitter)\.com/\S+)", "", _clean(t, 600))
    t = " ".join(t.split())
    au = data.get("author_url") or ""
    handle = (_TW_PROFILE.match(au) or [None, m.group(1) if m else ""])[1]
    ts = tweet_time(m.group(2)) if m else None
    return {"url": f"https://x.com/{handle}/status/{m.group(2)}" if m and handle else url, "author": _clean(data.get("author_name"), 60) or handle,
            "handle": handle, "text": t[:280], "ts": ts.isoformat() if ts else None}


_META = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR = re.compile(r'([a-zA-Z:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')


def parse_page(body: str) -> dict:
    """<title> and meta / og description of a page (what the project says about itself)."""
    title = re.search(r"<title[^>]*>(.*?)</title>", body or "", re.S | re.I)
    desc = None
    for tag in _META.findall(body or ""):
        a = {k.lower(): (v1 or v2) for k, v1, v2 in _ATTR.findall(tag)}
        if (a.get("name", "").lower() in ("description", "twitter:description") or a.get("property", "").lower() == "og:description") and a.get("content"):
            desc = desc or _clean(a["content"], 220)
    return {"title": _clean(title.group(1), 120) if title else None, "description": desc}


# ---------------------------------------------------------------------------------------------------------- collect
def _links(jup: dict | None, dex: dict | None, e: dict) -> dict:
    """Unified, de-duplicated social links from every source: {'twitter': [...], 'telegram': [...], 'website': [...]}."""
    out: dict[str, list[str]] = {"twitter": [], "telegram": [], "website": []}
    seen: set[str] = set()

    def add(kind, url):
        if isinstance(url, str) and url.lower().startswith(("http://", "https://")) and len(url) < 300 and _norm_url(url) not in seen:
            seen.add(_norm_url(url))
            host = (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.")
            if host in ("x.com", "twitter.com", "mobile.twitter.com"):           # projects often put their X post / account in the 'website' field
                kind = "twitter"
            elif host in ("t.me", "telegram.me"):
                kind = "telegram"
            elif host in NOT_A_SITE or host.endswith(".solscan.io"):
                return
            out[kind].append(url.strip())
    if jup:
        add("twitter", jup.get("twitter")); add("website", jup.get("website")); add("telegram", jup.get("telegram"))
    for s in (dex or {}).get("socials") or []:
        t = (s.get("type") or "").lower()
        if t in ("twitter", "telegram"):
            add(t, s.get("url"))
    for w in (dex or {}).get("websites") or []:
        add("website", w.get("url") if isinstance(w, dict) else w)
    for w in e.get("websites") or []:
        add("website", w)
    if e.get("twitter"):
        add("twitter", f"https://x.com/{e['twitter']}")
    if e.get("telegram"):
        add("telegram", f"https://t.me/{e['telegram']}")
    return out


def _jup_view(j: dict) -> dict:
    s1, a = j.get("stats1h") or {}, j.get("audit") or {}
    return {"twitter": j.get("twitter"), "website": j.get("website"), "telegram": j.get("telegram"), "dev": j.get("dev"), "holders": j.get("holderCount"),
            "launchpad": j.get("launchpad"), "graduated_at": j.get("graduatedAt"), "created_at": j.get("createdAt"),
            "organic": j.get("organicScore"), "organic_label": j.get("organicScoreLabel"), "icon": j.get("icon"),
            "buy_vol_1h": s1.get("buyVolume"), "buy_organic_vol_1h": s1.get("buyOrganicVolume"),
            "holder_change_1h": s1.get("holderChange"), "organic_buyers_1h": s1.get("numOrganicBuyers"), "traders_1h": s1.get("numTraders"),
            "audit": {"suspicious": bool(a.get("isSus")), "dev_pct": a.get("devBalancePercentage"), "top_holders_pct": a.get("topHoldersPercentage"),
                      "dev_mints": a.get("devMints"), "dev_migrations": a.get("devMigrations")}}


def _dex_view(arr) -> dict | None:
    best = max((p for p in arr or [] if isinstance(p, dict)), key=lambda p: ((p.get("liquidity") or {}).get("usd") or 0), default=None)
    if not best:
        return None
    info = best.get("info") or {}
    tx, pc, vol = best.get("txns") or {}, best.get("priceChange") or {}, best.get("volume") or {}
    return {"profile": bool(info), "websites": info.get("websites") or [], "socials": info.get("socials") or [], "boosts": (best.get("boosts") or {}).get("active"), "url": best.get("url"),
            "dex_id": best.get("dexId"), "txns": {"buys": (tx.get("h1") or {}).get("buys"), "sells": (tx.get("h1") or {}).get("sells")},
            "chg": {"m5": pc.get("m5"), "h1": pc.get("h1")}, "vol_h1": vol.get("h1")}


def _gt_pool_view(body) -> dict | None:
    """GeckoTerminal pool -> the same shape as _dex_view (fallback when DexScreener is rate-limited). Never claims a DexScreener profile."""
    d = ((_json(body) if body else None) or {}).get("data") or {}
    a = d.get("attributes") or {}
    if not a:
        return None
    f = lambda v: float(v) if v not in (None, "") else None
    pc, tx, vol = a.get("price_change_percentage") or {}, ((a.get("transactions") or {}).get("h1") or {}), a.get("volume_usd") or {}
    return {"profile": False, "websites": [], "socials": [], "boosts": None, "url": f"https://www.geckoterminal.com/solana/pools/{a.get('address')}" if a.get("address") else None,
            "dex_id": (((d.get("relationships") or {}).get("dex") or {}).get("data") or {}).get("id"), "txns": {"buys": tx.get("buys"), "sells": tx.get("sells")},
            "chg": {"m5": f(pc.get("m5")), "h1": f(pc.get("h1"))}, "vol_h1": f(vol.get("h1"))}


def _retry_get(url: str):
    st, body = HTTP(url)
    if st == 429:                                  # rate limited: one polite retry
        time.sleep(3.0)
        st, body = HTTP(url)
    return st, body


def prefetch(mints: list[str]) -> dict:
    """Jupiter and DexScreener both take many mints per call (30 per call here), so a whole scan needs 2-4 calls instead of ~80 and stays far under their
    free rate limits. -> {'jup': {mint: item}, 'dex': {mint: [pairs]}, 'failed': {...}, 'ok': {'jup': bool, 'dex': bool}}"""
    out = {"jup": {}, "dex": {}, "failed": {}, "ok": {"jup": True, "dex": True}}
    for i in range(0, len(mints), 30):
        chunk = mints[i:i + 30]
        q = ",".join(urllib.parse.quote(m) for m in chunk)
        st, body = _retry_get(f"https://lite-api.jup.ag/tokens/v2/search?query={q}")
        arr = _json(body) if st == 200 else None
        if isinstance(arr, list):
            for x in arr:
                if isinstance(x, dict) and x.get("id") in chunk:
                    out["jup"][x["id"]] = x
        else:
            out["ok"]["jup"] = False; out["failed"]["jupiter"] = f"HTTP {st}" if st else "unreachable"
        st, body = _retry_get(f"https://api.dexscreener.com/tokens/v1/solana/{q}")
        arr = _json(body) if st == 200 else None
        if isinstance(arr, list):
            for p in arr:
                a_ = ((p or {}).get("baseToken") or {}).get("address")
                if a_ in chunk:
                    out["dex"].setdefault(a_, []).append(p)
        else:
            out["ok"]["dex"] = False; out["failed"]["dexscreener"] = f"HTTP {st}" if st else "unreachable"
    return out


def gather(t: dict, now: datetime | None = None, pre: dict | None = None) -> dict:
    """Research one coin. t: token, symbol, name, enrich (GeckoTerminal profile). Never raises; every source may fail on its own.
    pre: the result of prefetch() (batched Jupiter / DexScreener lookups); without it the two profiles are fetched one by one."""
    now = now or datetime.now(timezone.utc)
    mint, e = t["token"], t.get("enrich") or {}
    failed: dict[str, str] = {}
    jup = dex = None
    if pre is not None:
        if mint in pre["jup"]:
            jup = _jup_view(pre["jup"][mint])
        elif not pre["ok"]["jup"]:
            failed["jupiter"] = pre["failed"].get("jupiter", "unreachable")
        if mint in pre["dex"]:
            dex = _dex_view(pre["dex"][mint])
        elif not pre["ok"]["dex"]:
            failed["dexscreener"] = pre["failed"].get("dexscreener", "unreachable")
    else:
        st, body = _retry_get(f"https://lite-api.jup.ag/tokens/v2/search?query={urllib.parse.quote(mint)}")
        arr = _json(body) if st == 200 else None
        if isinstance(arr, list):
            j = next((x for x in arr if isinstance(x, dict) and x.get("id") == mint), None)
            jup = _jup_view(j) if j else None
        else:
            failed["jupiter"] = f"HTTP {st}" if st else "unreachable"
        st, body = _retry_get(f"https://api.dexscreener.com/tokens/v1/solana/{urllib.parse.quote(mint)}")
        arr = _json(body) if st == 200 else None
        if isinstance(arr, list):
            dex = _dex_view(arr)
        else:
            failed["dexscreener"] = f"HTTP {st}" if st else "unreachable"
    if dex is None and t.get("pool"):
        st, body = _retry_get(f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{urllib.parse.quote(t['pool'])}")
        dex = _gt_pool_view(body) if st == 200 else None
    links = _links(jup, dex, e)
    tweets = []
    for u in links["twitter"]:
        m = _TW.match(u)
        if not m or len(tweets) >= 2:
            continue
        norm = f"https://x.com/{m.group(1)}/status/{m.group(2)}"
        st, body = _retry_get(f"https://publish.x.com/oembed?omit_script=1&url={urllib.parse.quote(norm, safe='')}")
        tw = parse_oembed(_json(body), norm) if st == 200 else None
        if tw:
            tweets.append(tw)
        else:
            failed.setdefault("x_post", f"HTTP {st}" if st else "unreachable")
    sites = []
    for u in links["website"]:
        host = (urllib.parse.urlparse(u).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in SKIP_SITE_HOSTS) or len(sites) >= 1:
            continue
        st, body = PAGE(u)
        pg = parse_page(body) if st == 200 and body else {}
        sites.append({"url": u, "host": host.removeprefix("www."), "ok": st == 200, "title": pg.get("title"), "description": pg.get("description")})
        if st != 200:
            failed["website"] = f"HTTP {st}" if st else "unreachable"
    rug, rfail = fetch_rug(mint) if os.environ.get("RUGCHECK", "true").lower() not in ("0", "false", "no", "off") else (None, None)
    followers = fetch_followers([x["handle"] for x in tweets if x.get("handle")])
    peers, pfail = search_peers(t, jup) if os.environ.get("VAMP_SEARCH", "true").lower() not in ("0", "false", "no", "off") else ([], None)
    return {"v": VERSION, "ts": now.isoformat(), "jup": jup, "dex": dex, "links": links, "tweets": tweets, "sites": sites, "failed": failed, "peers": peers, "peers_failed": pfail, "rug": rug, "rug_failed": rfail, "followers": followers}


def fetch_rug(mint: str) -> tuple[dict | None, str | None]:
    """RugCheck's public report (no key): holders, insider wallets, risks, authorities, creator balance. -> (summary, failure note)"""
    st, body = _retry_get(f"https://api.rugcheck.xyz/v1/tokens/{urllib.parse.quote(mint)}/report")
    d = _json(body) if st == 200 else None
    if not isinstance(d, dict) or "mint" not in d:
        return None, (f"RugCheck HTTP {st}" if st else "RugCheck unreachable")
    risks = [str(r.get("name")) for r in d.get("risks") or [] if isinstance(r, dict) and r.get("name") and str(r.get("level", "")).lower() != "info"]
    # P0 safety fields (read the FULL risks list, not the first five): creator history, Token-2022 extensions, holders without pools / infra, dev share, LP lock
    names = [str(r.get("name")) for r in d.get("risks") or [] if isinstance(r, dict)]
    te = d.get("token_extensions") or {}
    t22 = []
    if d.get("tokenProgram") == T22:
        t22 = [k for k in T22_HARD if te.get(k) not in (None, False, {}, [])]
        das = te.get("defaultAccountState")
        if das not in (None, {}, []) and "initialized" not in json.dumps(das).lower():
            t22.append("defaultAccountState")
    if ((d.get("transferFee") or {}).get("pct") or 0) > 0:
        t22.append("transferFee")
    pools = {m.get("pubkey") for m in d.get("markets") or []}
    accs = {a for m in d.get("markets") or [] for a in (m.get("liquidityA"), m.get("liquidityB"))}
    infra = {a for a, v in (d.get("knownAccounts") or {}).items() if (v or {}).get("type") in ("AMM", "LOCKER", "CLOB")}
    real = [h for h in d.get("topHolders") or [] if h.get("owner") not in pools | infra and h.get("address") not in accs | infra]
    sup = ((d.get("token") or {}).get("supply")) or 0
    ct = d.get("creatorTokens") or []
    extra = {
        "token_program": d.get("tokenProgram"), "t22_flags": t22, "creator": d.get("creator"),
        "creator_rug": "Creator history of rugged tokens" in names or bool(d.get("rugged")),
        "creator_tokens_n": len(ct),
        "creator_tokens_max_cap": max((c.get("marketCap") or 0) for c in ct) if ct else None,
        "top10_ex_infra": round(sum(h.get("pct") or 0 for h in real[:10]), 1) if real else None,
        "dev_pct": round(100 * (d.get("creatorBalance") or 0) / sup, 1) if sup else None,
        "lp_unlocked": "Large Amount of LP Unlocked" in names,
        "launchpad": (d.get("launchpad") or {}).get("platform"),
    }
    return {"holders": d.get("totalHolders"), "insiders": d.get("graphInsidersDetected") or 0, "risks": risks[:5], "creator_balance": d.get("creatorBalance"),
            "mint_revoked": d.get("mintAuthority") in (None, ""), "freeze_revoked": d.get("freezeAuthority") in (None, ""), "score": d.get("score_normalised"),
            "rugged": bool(d.get("rugged")), **extra}, None


def fetch_followers(handles: list[str]) -> dict:
    """Follower counts of the accounts behind the cited posts, only when an X API bearer token is configured (X_BEARER_TOKEN); otherwise {} and the write-up omits it."""
    tok = os.environ.get("X_BEARER_TOKEN")
    out: dict = {}
    if not tok:
        return out
    for h in list(dict.fromkeys(handles))[:2]:
        try:
            req = urllib.request.Request(f"https://api.x.com/2/users/by/username/{urllib.parse.quote(h)}?user.fields=public_metrics", headers={"Authorization": f"Bearer {tok}"})
            with urllib.request.urlopen(req, timeout=8) as r:
                m = (json.loads(r.read().decode()).get("data") or {}).get("public_metrics") or {}
            if m.get("followers_count") is not None:
                out[h.lower()] = int(m["followers_count"])
        except Exception:
            pass
    return out


def _jup_peer(x: dict) -> dict:
    return {"ca": x.get("id"), "symbol": x.get("symbol"), "name": x.get("name"), "created_at": (x.get("firstPool") or {}).get("createdAt") or x.get("createdAt"),
            "mcap": x.get("mcap") or x.get("fdv"), "liq": x.get("liquidity"), "url": f"https://dexscreener.com/solana/{x.get('id')}", "src": "Jupiter search"}


def _gt_peers(body) -> list[dict]:
    d = _json(body) if body else None
    toks = {x["id"]: x.get("attributes") or {} for x in (d or {}).get("included") or [] if isinstance(x, dict) and x.get("id")}
    out = []
    for p in (d or {}).get("data") or []:
        a = p.get("attributes") or {}
        tid = ((p.get("relationships") or {}).get("base_token") or {}).get("data", {}).get("id")
        tk = toks.get(tid) or {}
        if not tk.get("address"):
            continue
        f = lambda v: float(v) if v not in (None, "") else None
        out.append({"ca": tk["address"], "symbol": tk.get("symbol"), "name": tk.get("name"), "created_at": a.get("pool_created_at"), "mcap": f(a.get("market_cap_usd")) or f(a.get("fdv_usd")),
                    "liq": f(a.get("reserve_in_usd")), "url": f"https://www.geckoterminal.com/solana/pools/{a.get('address')}", "src": "GeckoTerminal search"})
    return out


def search_peers(t: dict, jup: dict | None) -> tuple[list[dict], str | None]:
    """Other tokens with this coin's ticker or name, with launch times: Jupiter token search (by ticker, then by name), GeckoTerminal pool search if Jupiter fails.
    Kept: only the look-alikes (see vamp.why_same). -> (peers, failure note)"""
    sym, name, mint = t.get("symbol") or "", t.get("name") or "", t["token"]
    found: dict[str, dict] = {}
    fail = None
    queries = [q for q in dict.fromkeys([sym, name]) if q and len(vamp_mod.norm(q)) >= 3]
    for q in queries:
        st, body = _retry_get(f"https://lite-api.jup.ag/tokens/v2/search?query={urllib.parse.quote(q)}")
        arr = _json(body) if st == 200 else None
        if isinstance(arr, list):
            for x in arr:
                if isinstance(x, dict) and x.get("id") and x["id"] != mint:
                    found.setdefault(x["id"], _jup_peer(x))
        else:
            fail = f"Jupiter search HTTP {st}" if st else "Jupiter search unreachable"
            break
    if fail and queries:                                         # Jupiter is down: GeckoTerminal (CoinGecko's on-chain data) answers instead
        st, body = _retry_get("https://api.geckoterminal.com/api/v2/search/pools?network=solana&include=base_token&query=" + urllib.parse.quote(name or sym))
        got = _gt_peers(body) if st == 200 else None
        if got is not None:
            fail = None
            for x in got:
                if x["ca"] != mint:
                    found.setdefault(x["ca"], x)
        else:
            fail += f"; GeckoTerminal search HTTP {st}" if st else "; GeckoTerminal search unreachable"
    me = {"symbol": sym, "name": name}
    keep = [p for p in found.values() if vamp_mod.why_same(me, {"symbol": p["symbol"], "name": p["name"]})]
    keep.sort(key=lambda p: p.get("created_at") or "9")
    return keep[:8], fail


def needs_refresh(rec: dict | None, now: datetime, ttl_h: float = 6.0) -> bool:
    if not rec or rec.get("v") != VERSION:
        return True
    try:
        age_h = (now - datetime.fromisoformat(rec["ts"])).total_seconds() / 3600
    except Exception:
        return True
    return age_h >= ttl_h or (bool(rec.get("failed")) and age_h >= 0.5)


def _is_junk_row(r: dict) -> bool:
    """Would this scan row be hidden as junk (thin liquidity, risky mint / holders / safety flags) judging by what is already known? Unknown or broken data counts as clean."""
    try:
        from . import filter as filt
        return bool(filt.classify(r)["junk"])
    except Exception:
        return False


def priority_order(rows: list[dict]) -> list[dict]:
    """Research order: clean (non-junk) coins first, newest first inside each group, then junk coins, newest first. Stable for ties; the caller's list is not changed."""
    def age(r):
        a = r.get("age_h")
        return float(a) if isinstance(a, (int, float)) else float("inf")
    flagged = [(1 if _is_junk_row(r) else 0, age(r), i, r) for i, r in enumerate(rows)]
    flagged.sort(key=lambda x: x[:3])
    return [x[3] for x in flagged]


def collect(store, rows: list[dict], now: datetime | None = None, max_n: int | None = None, workers: int = 6, log=print) -> dict:
    """Research the first max_n rows in priority order (clean coins first, then newest; see priority_order); cached per coin for LORE_TTL_H.
    Attaches r['lore'] on every row that has a record."""
    env = os.environ
    now = now or datetime.now(timezone.utc)
    stats = {"researched": 0, "cached": 0, "skipped": 0, "http_calls": 0}
    if env.get("LORE_ENABLED", "true").lower() in ("0", "false", "no", "off"):
        return stats
    max_n = int(env.get("LORE_MAX_PER_SCAN", max_n if max_n is not None else 40))
    ttl = float(env.get("LORE_TTL_H", 6))
    todo = []
    for r in rows:                                      # attach the cached record first: its RugCheck / Jupiter data decides who is junk
        rec = store.lore_get(r["token"])
        if rec:
            r["lore"] = rec
    for i, r in enumerate(priority_order(rows)):
        rec = r.get("lore")
        if i >= max_n:
            stats["skipped"] += 1
        elif needs_refresh(rec, now, ttl):
            todo.append(r)
        else:
            stats["cached"] += 1
    c0 = CALLS["n"]
    if todo:
        pre = prefetch([r["token"] for r in todo])
        def work(r):
            try:
                return r, gather({"token": r["token"], "pool": r.get("pool"), "symbol": r["symbol"], "name": r.get("name"), "enrich": r.get("enrich") or {}}, now, pre)
            except Exception:
                return r, None
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for r, rec in ex.map(work, todo):
                if rec:
                    store.lore_put(r["token"], rec)
                    r["lore"] = rec
                    stats["researched"] += 1
    stats["http_calls"] = CALLS["n"] - c0
    fails: dict[str, int] = {}
    for r in rows:
        for k, v in ((r.get("lore") or {}).get("failed") or {}).items():
            fails[f"{k} {v}"] = fails.get(f"{k} {v}", 0) + 1
    stats["failed"] = fails
    log(f"  lore: {stats['researched']} researched, {stats['cached']} from cache, {stats['skipped']} beyond the per-scan limit, {stats['http_calls']} free HTTP calls (no CoinGecko credits)"
        + (f"; unreachable: {fails}" if fails else ""))
    return stats


# ---------------------------------------------------------------------------------------------------------- assess
def _dt(ts):
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except Exception:
        return None


def _ago(dt: datetime | None, now: datetime) -> str:
    if not dt:
        return ""
    s = (now - dt).total_seconds()
    return "just now" if s < 90 else f"{int(s // 60)} min ago" if s < 5400 else f"{s / 3600:.0f}h ago" if s < 172800 else f"{s / 86400:.0f}d ago" if s < 86400 * 60 else f"{s / 86400 / 30:.0f} months ago" if s < 86400 * 700 else f"{s / 86400 / 365:.0f} years ago"


def _gap_txt(sec: float) -> str:
    return f"{max(sec, 60) / 60:.0f} min" if sec < 5400 else f"{sec / 3600:.0f}h"


def _age_txt(age_h) -> str:
    return f"{age_h * 60:.0f} min" if age_h < 1.5 else f"{age_h:.0f}h" if age_h < 48 else f"{age_h / 24:.0f}d"


def _tidy_post(text: str, n: int) -> str:
    """A post as a short phrase: no 'JUST IN:' lead, emoji, links, hashtags or trailing ellipsis."""
    x = re.sub(r"https?://\S+|pic\.x\.com/\S+", " ", str(text or ""))
    x = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]+", " ", x)
    x = re.sub(r"(?i)^\s*(?:\W*)(just in|breaking(?: news)?|alert|update|news)\s*[:\-–—!]*\s*", "", x.strip())
    x = " ".join(x.split()).strip(" •·-–—:")
    x = re.sub(r"\s*(?:…|\.\.\.)+\s*$", "", x)
    x = x if len(x) <= n else x[:n].rsplit(" ", 1)[0].rstrip(" ,;:-•")
    return x.rstrip(".!") if x.count(".") <= 1 else x


def _q(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return "“" + (text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…") + "”"


def _first_sentence(txt: str, limit: int) -> str:
    txt = " ".join(str(txt or "").split())
    m = re.match(r"(.+?[.!?])(\s|$)", txt)
    s = m.group(1) if m and len(m.group(1)) >= 25 else txt
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _handle_of(url: str) -> str | None:
    m = _TW_PROFILE.match(url or "")
    return m.group(1) if m else None


def assess(t: dict, rec: dict | None, conf: dict | None, now: datetime | None = None, comps: list[dict] | None = None, copycats: int = 0,
           theme_label: str | None = None) -> dict:
    """The story strength and the short thesis for one coin.
    t: symbol, name, age_h, enrich, flags, cap_usd, liq, vol_h1, chg_h1, metrics, theme, hint. rec: gather() result (or None = not researched yet).
    conf: confirm.py result (news sources / context). comps: other coins of this scan [{symbol, cap, theme}]. theme_label: RISING / STEADY / ... of the coin's theme."""
    now = now or datetime.now(timezone.utc)
    rec, conf, e, h = rec or {}, conf or {}, t.get("enrich") or {}, t.get("hint")
    sym, name = t["symbol"], t.get("name") or t["symbol"]
    jup, links = rec.get("jup") or {}, rec.get("links") or _links(None, None, e)
    parts: list[str] = []
    pts = 0.0
    sources: list[dict] = []
    indep: set[str] = set()

    # ---- posts the coin cites (the lore / catalyst) ---------------------------------------------------------------------
    tweets = []
    for tw in rec.get("tweets") or []:
        dt = _dt(tw.get("ts"))
        age_h = (now - dt).total_seconds() / 3600 if dt else None
        tweets.append({**tw, "dt": dt, "age_h": age_h, "ago": _ago(dt, now)})
    tweets.sort(key=lambda x: x["age_h"] if x["age_h"] is not None else 1e9)
    all_tweets = tweets                                       # promo / shill posts ("my call", "join my telegram", "31x") never count as evidence, authors or quotes
    tweets = [x for x in all_tweets if not wu_mod.is_promo(x.get("text"))]
    promo_n = len(all_tweets) - len(tweets)
    xw_c = {k_: [it for it in ((conf or {}).get("x_watch") or {}).get(k_) or [] if not (isinstance(it, dict) and wu_mod.is_promo(it.get("text") or it.get("title")))]
            for k_ in ("mentions", "catalysts")}
    promo_n += sum(len(((conf or {}).get("x_watch") or {}).get(k_) or []) - len(xw_c[k_]) for k_ in ("mentions", "catalysts"))
    tw = tweets[0] if tweets else None
    fresh_tw = bool(tw and tw["age_h"] is not None and tw["age_h"] <= FRESH_H)
    if tw:
        indep.add("post")
        if fresh_tw:
            pts += 30; parts.append(f"fresh catalyst: it cites an X post by {tw['author']} from {tw['ago']} (+30)")
        elif tw["age_h"] is not None and tw["age_h"] <= 24 * 30:
            pts += 14; parts.append(f"it cites an X post by {tw['author']} from {tw['ago']} (+14, not fresh)")
        else:
            pts += 9; parts.append(f"it points back to an old X post by {tw['author']} ({tw['ago']}): lore, not a catalyst (+9)")
        sources.append({"kind": "post", "label": f"X post by {tw['author']}" + (f" (@{tw['handle']})" if tw.get("handle") else ""), "title": _q(tw["text"], 140),
                        "url": tw["url"], "ago": tw["ago"]})

    # ---- news about the coin (counted) and about its theme / concept (context only) --------------------------------------
    news = []
    for s in conf.get("sources") or []:
        if s.get("kind") == "news" and s.get("url"):
            dt = _dt(s.get("ts"))
            news.append({**s, "age_h": (now - dt).total_seconds() / 3600 if dt else None})
    news.sort(key=lambda x: x["age_h"] if x["age_h"] is not None else 1e9)
    nw = news[0] if news else None
    if nw:
        indep.add("news")
        if nw["age_h"] is not None and nw["age_h"] <= 48:
            pts += 22; parts.append(f"fresh news names the coin ({nw['source']}, {nw.get('ago') or ''}) (+22)")
        else:
            pts += 10; parts.append(f"news names the coin ({nw['source']}, {nw.get('ago') or 'older'}) (+10)")
        for n_ in news[:2]:
            sources.append({"kind": "news", "label": n_.get("source") or "News", "title": _q(n_["title"], 130), "url": n_["url"], "ago": n_.get("ago")})
    other_conf = [s for s in conf.get("sources") or [] if s.get("kind") != "news"]
    tg_n, pump_live = (0, 0), False
    for s in other_conf:
        if s.get("provider") == "x_watch" and wu_mod.is_promo(s.get("text") or s.get("title")):
            promo_n += 1
            continue
        if s.get("provider") in ("coingecko_trending",) and s.get("url"):
            indep.add("trending"); pts += 10; parts.append("CoinGecko lists it as trending (+10)")
            sources.append({"kind": "trending", "label": "CoinGecko trending", "title": _q(s["title"], 120), "url": s["url"], "ago": s.get("ago")})
        elif s.get("provider") == "reddit" and s.get("url"):
            indep.add("reddit"); pts += 6
            sources.append({"kind": "social", "label": "Reddit", "title": _q(s["title"], 120), "url": s["url"], "ago": s.get("ago")})
        elif s.get("provider") == "x_watch":
            handle = (s.get("handle") or (s.get("source") or "").lstrip("@") or "watchlist")
            kind = s.get("x_kind") or s.get("kind")
            w_ = 24 if kind == "catalyst" else 14
            indep.add("x_watch"); pts += w_
            parts.append(("watchlist catalyst: a post by @" + handle + f" (+{w_})") if kind == "catalyst" else (f"X watchlist mention by @{handle} (+{w_})"))
            sources.append({"kind": "post", "label": s.get("label") or f"X post by @{handle}", "title": _q(s.get("text") or s.get("title") or "", 140),
                            "url": s.get("url"), "ago": None})
        elif s.get("provider") == "pumpfun":
            pump_live = True
            indep.add("pumpfun"); pts += 4; parts.append("live-streaming on pump.fun (+4)")
            sources.append({"kind": "social", "label": "pump.fun", "title": s["title"], "url": s.get("url"), "ago": None})
    ctx_news = [s for s in conf.get("context") or [] if s.get("url") and s.get("kind") == "news"]
    live_trend = bool(ctx_news) or theme_label == "RISING" or bool(h and (h.get("metas") or h.get("type") == "META"))
    if ctx_news:
        pts += 8; parts.append("the thing its name references is in the news right now (+8)")
        for s in ctx_news[:1]:
            sources.append({"kind": "context", "label": f"Related news (not about this coin): {s.get('source') or ''}".strip(), "title": _q(s["title"], 120), "url": s["url"], "ago": s.get("ago")})
    elif theme_label == "RISING":
        pts += 6; parts.append("its theme is heating up (+6)")

    # ---- the free narrative sources on the meta keyword / the coin's reference term: Google Trends and the crypto press ------------------
    meta = wu_mod.meta_of(t["token"], comps or [])
    from .coinstory import concept_of as _concept_of
    _cw0 = _concept_of(name, sym)
    terms = list(dict.fromkeys(x for x in ((meta or {}).get("kw"), (_cw0 or {}).get("word")) if x))
    trend_hits = [h_ for h_ in (sig_mod.trend_hit(x) for x in terms) if h_]
    press = [(x, sig_mod.press_hits(x, now=now)) for x in terms]
    press = [(x, ph) for x, ph in press if ph]
    if trend_hits:
        indep.add("trends"); pts += 8; live_trend = True
        parts.append(f"Google searches for “{trend_hits[0]['term']}” are rising (+8)")
        sources.append({"kind": "trend", "label": "Google Trends", "title": f"“{trend_hits[0]['term']}” in the trending search “{trend_hits[0]['query']}”" + (f" ({trend_hits[0]['traffic']} searches)" if trend_hits[0].get("traffic") else ""),
                        "url": "https://trends.google.com/trending", "ago": None})
    if press:
        indep.add("press"); pts += 6; live_trend = True
        names_ = ", ".join(dict.fromkeys(p_["source"] for _, ph in press for p_ in ph))
        parts.append(f"crypto press is covering “{press[0][0]}” ({names_}) (+6)")
        p0 = press[0][1][0]
        sources.append({"kind": "context", "label": f"Press on the {press[0][0]} meta (not about this coin): {p0['source']}", "title": _q(p0["title"], 120), "url": p0["url"], "ago": None})

    # ---- the narrative feed -----------------------------------------------------------------------------------------------
    hint_risk = bool(h and h.get("risk") and not h.get("faded"))
    if h and not h.get("faded"):
        if hint_risk:
            pts -= 20; parts.append("Narrative watch flagged it as a risk (-20)")
        elif h.get("level") == "strong":
            indep.add("watch"); w_ = 30 if h.get("confirms") else 18; pts += w_; parts.append(f"Narrative watch tracked this exact coin (+{w_})")
        elif h.get("level") == "weak":
            pts += 7; parts.append("it matches an active meta in Narrative watch by name (+7)")
        if h.get("story"):
            for u in (h.get("urls") or [])[:1]:
                sources.append({"kind": "watch", "label": "Narrative watch" + (" (by name only)" if h.get("level") == "weak" else ""), "title": _q(h["story"], 130), "url": u, "ago": None})
            if not (h.get("urls") or []):
                sources.append({"kind": "watch", "label": "Narrative watch" + (" (by name only)" if h.get("level") == "weak" else ""), "title": _q(h["story"], 130), "url": None, "ago": None})

    # ---- what the project says about itself ---------------------------------------------------------------------------------
    desc = e.get("description") if e.get("description") else None
    site = next((s for s in rec.get("sites") or [] if s.get("ok")), None)
    site_desc = (site or {}).get("description")
    site_title = (site or {}).get("title")
    if desc and len(desc) >= 40:
        pts += 10; parts.append("it has a written description (+10)")
        sources.append({"kind": "profile", "label": "GeckoTerminal", "title": "token page and chart (the description counts as evidence only)",
                        "url": f"https://www.geckoterminal.com/solana/pools/{t['pool']}" if t.get("pool") else None, "ago": None})
    if site and (site_desc or (site_title and re.search(re.escape(sym) + "|" + re.escape(name.split()[0]) if name else sym, site_title, re.I))):
        indep.add("site"); pts += 9; parts.append(f"its website says what it is ({site['host']}) (+9)")
        sources.append({"kind": "site", "label": f"Website {site['host']}", "title": "the project's own site (evidence only)", "url": site["url"], "ago": None})
    elif links["website"]:
        pts += 4; parts.append("it lists a website (+4)")
        u = links["website"][0]
        sources.append({"kind": "link", "label": "Website", "title": urllib.parse.urlparse(u).hostname or u, "url": u, "ago": None})
    prof_handles = [h_ for h_ in (_handle_of(u) for u in links["twitter"]) if h_]
    if prof_handles and not tw:
        pts += 6; parts.append(f"it has an X account (@{prof_handles[0]}) (+6)")
        sources.append({"kind": "link", "label": "X account", "title": "@" + prof_handles[0], "url": f"https://x.com/{prof_handles[0]}", "ago": None})
    if links["telegram"]:
        pts += 4; parts.append("it has a Telegram group (+4)")
        sources.append({"kind": "link", "label": "Telegram", "title": links["telegram"][0].replace("https://t.me/", "@"), "url": links["telegram"][0], "ago": None})
    dex = rec.get("dex") or {}
    if dex.get("profile"):
        indep.add("dexscreener"); pts += 4
        sources.append({"kind": "link", "label": "DexScreener profile" + (" (paid boost active, not proof)" if dex.get("boosts") else ""), "title": "token profile", "url": dex.get("url"), "ago": None})
    if len(indep) >= 2:
        bonus = min(12, 6 * (len(indep) - 1))
        pts += bonus; parts.append(f"{len(indep)} independent kinds of evidence (+{bonus})")
    pts = max(0.0, min(100.0, pts))
    # the strength needs a real story: links alone are 'thin', and only a catalyst, news, a tracked coin or a description gets past that
    xw_hit = bool(xw_c["catalysts"] or xw_c["mentions"] or "x_watch" in indep)
    has_core = bool(tw or nw or xw_hit or (h and h.get("level") == "strong" and not hint_risk) or (desc and len(desc) >= 40) or (site and (site_desc or site_title)))
    # a story needs a catalyst: links and a description make a coin 'thin' (it exists), only a cited post, news, a tracked coin or a live trend make it 'emerging'
    has_catalyst = bool(tw or nw or xw_hit or ctx_news or trend_hits or press or "trending" in indep or (h and h.get("level") == "strong" and not hint_risk and not h.get("faded")))
    fresh_cat = bool(fresh_tw or xw_hit or (nw and nw["age_h"] is not None and nw["age_h"] <= 48) or "trending" in indep or trend_hits or press or (h and h.get("level") == "strong" and h.get("confirms")))
    # distinct non-promo X authors behind the story (the coin's own account is not independent); STRONG needs two of them
    own_x = {h_.lower() for h_ in (_handle_of(u) for u in links["twitter"] if "/status/" not in u) if h_}
    authors = {(x.get("handle") or x.get("author") or "").lstrip("@").lower() for x in tweets}
    authors |= {str(it.get("handle") or "").lstrip("@").lower() for it in xw_c["mentions"] + xw_c["catalysts"] if isinstance(it, dict)}
    authors |= {str(s_.get("handle") or (s_.get("source") or "")).lstrip("@").lower() for s_ in other_conf if s_.get("provider") == "x_watch" and not wu_mod.is_promo(s_.get("text") or s_.get("title"))}
    authors = sorted(a_ for a_ in authors if a_ and a_ not in own_x)
    real_x = bool(tweets or xw_c["mentions"] or xw_c["catalysts"] or any(s_.get("provider") == "x_watch" for s_ in other_conf if not wu_mod.is_promo(s_.get("text") or s_.get("title"))))
    # a real story names the coin: a non-promo X post, a headline about it, or a Narrative-watch ping on this exact coin (trending / press / links alone are not one)
    real_story = bool(real_x or nw or (h and h.get("level") == "strong" and not h.get("faded")))
    strength = ("STRONG" if pts >= 50 and has_core and has_catalyst and fresh_cat and len(indep) >= 2 and len(authors) >= 2 else
                "EMERGING" if pts >= 30 and has_core and has_catalyst else "THIN" if pts >= 10 else "NONE")
    if hint_risk and strength in ("STRONG", "EMERGING"):
        strength = "THIN"
    if not real_story and strength in ("STRONG", "EMERGING"):     # only promo posts, trends or links behind it: no real story, so it is at most 'thin'
        strength = "THIN"
    if promo_n:
        parts.append(f"ignored {promo_n} promo / shill post{'s' if promo_n != 1 else ''} (not evidence)")

    # ---- Viral: born from a trending moment. Needs a fresh catalyst AND trending signals; a name keyword never decides it ---------
    def _age(x):
        d_ = _dt(x.get("ts"))
        return (now - d_).total_seconds() / 3600 if d_ else None
    cat_fresh = []
    if tw and tw["age_h"] is not None and tw["age_h"] <= 48:
        cat_fresh.append("a fresh post")
    if nw and nw["age_h"] is not None and nw["age_h"] <= 48:
        cat_fresh.append(f"a {nw.get('source') or 'news'} headline")
    watch_on = bool(h and h.get("level") == "strong" and h.get("confirms") and not hint_risk and not h.get("faded"))
    if xw_hit:
        cat_fresh.append("a watchlist X post")
    if watch_on:
        cat_fresh.append("a Narrative watch ping")
    trend = []
    if "trending" in indep:
        trend.append("CoinGecko trending")
    n_fresh = len([n_ for n_ in news if n_["age_h"] is not None and n_["age_h"] <= 48])
    if n_fresh >= 2:
        trend.append(f"{n_fresh} fresh headlines")
    if any((_age(c_) or 99) <= 24 for c_ in ctx_news):
        trend.append("news in the last 24h about what the name references")
    if trend_hits:
        trend.append(f"Google searches for “{trend_hits[0]['term']}” rising")
    if press:
        trend.append(f"crypto press covering “{press[0][0]}”")
    xw = xw_c
    if (xw.get("catalysts") or xw.get("mentions")):
        n_w = len(xw.get("catalysts") or []) + len(xw.get("mentions") or [])
        trend.append(f"mentioned in {n_w} watchlist X post{'s' if n_w != 1 else ''}")
    if pump_live:
        trend.append("live on pump.fun")
    if dex.get("boosts"):
        trend.append("DexScreener boost (paid, so only a weak signal)")
    hc_ = jup.get("holder_change_1h")
    if hc_ is not None and 50 <= hc_ <= 500 and (t.get("age_h") or 0) >= 2:
        trend.append(f"holders +{hc_:.0f}% in an hour")
    if jup.get("organic_label") == "high":
        trend.append("high organic trading (Jupiter)")
    if copycats >= 2:
        trend.append(f"{copycats} copycats launched on the same thing")
    if watch_on:
        trend.append("tracked by Narrative watch")
    is_viral = bool(cat_fresh and trend and not hint_risk and strength != "NONE")
    viral = {"is": is_viral, "signals": trend if is_viral else [], "catalyst": cat_fresh[:2] if is_viral else [],
             "reason": ("Viral moment: " + " and ".join(cat_fresh[:2]) + ", plus " + ", ".join(trend[:3])) if is_viral else ""}
    if is_viral:
        parts.append("viral moment: " + viral["reason"].removeprefix("Viral moment: "))

    # ---- theme from the evidence (the name is only a fallback) -----------------------------------------------------------------
    def _strip_name(tx: str) -> str:               # a headline that repeats the coin's own name ('Quantum Inu surges') says nothing about its topic
        for w_ in sorted({name, sym, f"${sym}"}, key=len, reverse=True):
            if w_ and len(w_) >= 3:
                tx = re.sub(re.escape(w_), " ", tx or "", flags=re.I)
        return tx
    ev_texts = [("the post it cites", _strip_name(x["text"])) for x in tweets] + [("the headlines", _strip_name(n_["title"])) for n_ in news[:3]]
    ev_texts += [("its site", _strip_name(" ".join(x for x in (site_title, site_desc) if x)))] if (site_title or site_desc) else []
    et = evidence_theme(ev_texts)
    if not et and desc:                             # a token-page description alone is weak: it needs two distinct words pointing at the same theme
        d_ = evidence_theme([("its token page", _strip_name(desc))])
        et = d_ if d_ and len({h for h, _ in d_["hits"]}) >= 2 else None
    et_view = None
    if et:
        w_ = sorted({h for h, _ in et["hits"]})[:3]
        where = et["hits"][0][1]
        et_view = {"theme": et["theme"], "hits": w_, "where": where, "reason": f"story evidence: {', '.join(w_)} in {where}"}
    if desc:
        ev_texts += [("its token page", _strip_name(desc))]

    # ---- vamp / OG: is this a copy of an earlier token on the same story? ---------------------------------------------------------
    j_created = _dt(jup.get("created_at")) if jup else None
    me_v = {"token": t["token"], "symbol": sym, "name": name, "created": j_created or ((now - timedelta(hours=t["age_h"])) if t.get("age_h") is not None else None),
            "tweets": [x["url"] for x in all_tweets], "liq": t.get("liq")}
    scan_peers = [{"token": c["token"], "symbol": c.get("symbol"), "name": c.get("name"), "created": (now - timedelta(hours=c["age_h"])) if c.get("age_h") is not None else None,
                   "cap": c.get("cap"), "liq": c.get("liq"), "tweets": c.get("tweets") or []} for c in (comps or []) if c.get("token")]
    vm = vamp_mod.detect(me_v, scan_peers, (rec or {}).get("peers"))
    vamp_line, og_src = None, None
    if vm["role"] == "vamp":
        o = vm["og"]
        vamp_line = f"Vamp of ${o['symbol']}" + (f" ({mc.fmt(o['cap'])})" if o.get("cap") else "") + "."
        og_src = {"kind": "og", "label": f"Original ${o['symbol']}", "title": f"the token this coin copies ({_cap_txt(o.get('cap'))}, CA {o['short']})", "url": o["url"], "ago": None}
        parts.append(f"vamp of ${o['symbol']} ({', '.join(vm['basis'])})")
    elif vm["role"] == "og":
        n_ = len(vm["copies"])
        _u = list(dict.fromkeys(f"${c['symbol']}" for c in vm["copies"]))
        names_ = ", ".join(_u[:3])
        vamp_line = f"OG, with {n_} vamp{'s' if n_ != 1 else ''} after it ({names_})."
        parts.append(f"OG: {n_} vamp(s) launched after it")
    vm = {**vm, "line": vamp_line, "badge": {"vamp": "Vamp", "og": "OG"}.get(vm["role"]), "copies_n": len(vm["copies"])}

    # ---- the narrative sentences ------------------------------------------------------------------------------------------
    cg = None
    from .coinstory import concept_of
    cw = concept_of(name, sym)
    what = catalyst = drivers = None
    # The 'what' is written in our own words from facts (name, age, launchpad, theme, a concept read from the name / the project's own text).
    # Token-page and website descriptions are evidence only: they count for the rating and sit in the sources, they are never pasted into the narrative.
    # The narrative leads the thesis: the story the coin rides, in one sentence, never 'X is a meme coin', never a time phrase, no 'why now' label.
    # The cited text is quoted (cleaned of 'JUST IN', emoji and links) so nothing is invented; who posted it and when sit in the sources.
    if tw:
        q_ = _q(_tidy_post(tw["text"], 170), 175)
        catalyst = f"{name} rides {q_}." if fresh_tw else f"{name} leans on an older post, {_q(_tidy_post(tw['text'], 140), 145)} (lore, not a fresh catalyst)."
    elif nw:
        catalyst = f"{name} rides the news {_q(nw['title'], 150)}."
    elif h and h.get("story") and not hint_risk and not h.get("faded") and h.get("level") == "strong":
        catalyst = f"{name} rides {_first_sentence(h['story'], 170).rstrip('.')}."
    elif h and h.get("story") and not hint_risk and not h.get("faded") and h.get("level") == "weak":
        catalyst = f"{name} may tie to {_first_sentence(h['story'], 150).rstrip('.')} (by name only, unconfirmed)."
    elif ctx_news:
        catalyst = f"Possible trend tie (not about this coin): {_q(ctx_news[0]['title'], 120)}."
    if catalyst:
        what = catalyst
    elif et_view:                                   # no catalyst, but the site / page points at a topic
        what = f"{name} plays on {'an' if et_view['theme'][0] in 'AEIOU' else 'a'} {et_view['theme']} angle ({', '.join(et_view['hits'])} in {et_view['where']})."
    elif cw:                                        # the name is the only clue, and it is labelled as a guess
        what = f"{name} reads as a nod to {cw['phrase']} (a guess from the name)."
    else:
        what = None
    drivers = None                                  # who is pushing the coin is not part of the thesis; the cited post sits in the sources
    # ---- write-up fields (thesis / lead); filled in finish_writeup from token-specific evidence only
    social = []
    for s in (conf or {}).get("sources") or []:
        if s.get("kind") == "news":
            continue
        if s.get("provider") == "x_watch" and wu_mod.is_promo(s.get("text") or s.get("title")):
            continue
        if s.get("provider") in ("reddit", "x", "x_watch", "crypto_rss") or s.get("kind") in ("post", "social", "mention", "catalyst"):
            if s.get("title"):
                social.append({"kind": s.get("provider") or s.get("kind"), "title": s["title"],
                               "source": s.get("source") or s.get("label"), "about": True})
    ev = {"token": t.get("token"),
          "post": {"text": _tidy_post(tw["text"], 160), "handle": tw.get("handle")} if tw else None,
          "social": [x_ for x_ in social if str(x_.get("kind") or "").lower() in ("x", "x_watch", "x_search", "twitter")],
          "own_handles": [h_ for h_ in (_handle_of(u) for u in links["twitter"] if "/status/" not in u) if h_],
          "x_watch": xw_c,
          }
    dex_ = rec.get("dex") if rec else None
    rug = rec.get("rug") if rec else None
    # copycats: other tokens with this ticker / a near-identical name (scan peers + the Jupiter / GeckoTerminal search), minus the original of a vamp
    og_ca = (vm.get("og") or {}).get("ca")
    cp: dict[str, dict] = {}
    for p_ in list(scan_peers) + vamp_mod.search_candidates((rec or {}).get("peers")):
        if p_.get("token") and p_["token"] not in (t["token"], og_ca) and (vamp_mod.why_same(me_v, p_) or (p_.get("symbol") or "").upper() == sym.upper()):
            cp.setdefault(p_["token"], {"symbol": p_.get("symbol"), "name": p_.get("name"), "cap": p_.get("cap")})
    meta_view = {"kw": meta["kw"], "n": meta.get("n")} if meta else None
    wu_args = {"name": name, "sym": sym, "meta": meta_view, "dex": dex_, "rug": rug, "strength": strength,
               "confirmed": bool(conf and conf.get("status") == "CONFIRMED"), "fresh_post": fresh_tw, "researched": bool(rec), "peers": list(cp.values())[:4],
               "kill_levels": {"liq": (t.get("liq") or 0) * 0.6 or None, "cap": (t.get("cap_usd") or 0) * 0.6 or None},
               "ev": ev, "jup": jup, "enrich": t.get("enrich") or {}}
    lines: list[str] = []
    seen, uniq = set(), []
    for s in sources:
        k = (s["kind"], s.get("url") or s["title"])
        if k not in seen:
            seen.add(k); uniq.append(s)

    # ---- the thesis -------------------------------------------------------------------------------------------------------
    cap, liq, v1 = t.get("cap_usd"), t.get("liq"), t.get("vol_h1")
    if og_src:                                     # after the post / news link, labelled with the original's ticker (never 'OG' next to an X link)
        uniq.insert(min(1, len(uniq)), og_src)
    th = _thesis(t, rec, jup, tw, fresh_tw, nw, h, hint_risk, strength, cw, comps or [], copycats, cap, liq, v1, now, tweets, vm)
    if is_viral:
        th["why"] = [viral["reason"] + "."] + th["why"]
    wu = {"thesis": None, "thesis_short": None, "lead": None, "first": None, "narrative": None}
    out = {"strength": strength, "label": LABEL[strength], "points": round(pts, 1), "parts": parts, "story": lines, "what": what, "catalyst": catalyst,
            "drivers": drivers, "sources": uniq[:7], "has_story": strength != "NONE", "real_story": real_story, "authors": authors, "promo_ignored": promo_n, "researched": bool(rec), "failed": rec.get("failed") or {}, "checked_at": rec.get("ts"), "thesis": th,
            "rank_boost": RANK_BOOST[strength], "live_trend": live_trend, "free_signals": {"trends": trend_hits[:1], "press": [{"term": x, "sources": [p_["source"] for p_ in ph]} for x, ph in press[:1]], "x_watch": xw_c, "pumpfun": pump_live}, "viral": viral, "evidence_theme": et_view, "vamp": vm, "writeup": wu, "wu_args": {**wu_args, "t": {k_: t.get(k_) for k_ in ("cap_usd", "cap_kind", "cap_status", "liq", "vol_h1", "dex_id", "chg_m5", "chg_h1", "buys_h1", "sells_h1", "metrics", "cg_categories", "smart")}, "vm": vm}}
    finish_writeup(out, None)
    return out


def finish_writeup(lv: dict, conviction: str | None) -> dict:
    """Fill writeup.thesis / lead / thesis_short (and first). Idempotent; returns lv."""
    a = lv.get("wu_args")
    if not a:
        return lv
    packed = wu_mod.compose(a["name"], a["sym"], a["meta"], a["t"], a["dex"], a["rug"], a["strength"], a["vm"], a["peers"], a["kill_levels"], a.get("ev"),
                            jup=a.get("jup"), enrich=a.get("enrich"), conviction=conviction or (lv.get("thesis") or {}).get("conviction"),
                            confirmed=a.get("confirmed") or False, fresh_post=a.get("fresh_post") or False, researched=a.get("researched", True))
    lv.setdefault("writeup", {}).update(packed)
    lv["writeup"]["narrative"] = packed["thesis"]  # older cards still read this key
    lv["story"] = [packed["thesis"]]
    return lv


def comp_extra(name: str, symbol: str, rec: dict | None, conf: dict | None = None) -> dict:
    """What the meta-cluster detection needs from a coin of the scan: the words of its X posts only (the post its X link cites and the xwatch feed matches).
    Website text, news and the coin's name are not inputs."""
    texts, cat = [], None
    for tw in (rec or {}).get("tweets") or []:
        if wu_mod.is_promo(tw.get("text")):
            continue
        texts.append(tw.get("text") or "")
        cat = cat or _tidy_post(tw.get("text") or "", 120)
    xw = (conf or {}).get("x_watch") or {}
    for it in list(xw.get("catalysts") or []) + list(xw.get("mentions") or []):
        if isinstance(it, dict) and it.get("text"):
            texts.append(it["text"])
            cat = cat or _tidy_post(it["text"], 120)
    return {"kw": wu_mod.keywords(name, symbol, texts), "cat": cat or None}


_SIG_LOADED = {"t": 0.0}


def load_signals(store, fetch: bool = False) -> dict:
    """Free narrative sources (Trends, press RSS, pump.fun) plus the X watchlist into STATE. Cache-only unless fetch=True; re-read at most once a minute."""
    if os.environ.get("SIGNALS_ENABLED", "true").lower() in ("0", "false", "no", "off"):
        return {}
    if not fetch and time.time() - _SIG_LOADED["t"] < 60 and sig_mod.STATE.get("status"):
        return sig_mod.STATE["status"]
    try:
        st = sig_mod.refresh(store, fetch=fetch)
        try:
            from . import xwatch
            xwatch.refresh(store, fetch=fetch)
        except Exception:
            pass
        _SIG_LOADED["t"] = time.time()
        return st
    except Exception:
        return {}


def backdrop(store, ttl_s: float = 1800.0) -> dict:
    """BTC / SOL 24h change from CoinGecko's public price endpoint, cached in the store (one call per half hour). Sets writeup.BACKDROP."""
    b = None
    try:
        b = store.src_get("backdrop", ttl_s)
        if b is None:
            st, body = _retry_get("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,solana&vs_currencies=usd&include_24hr_change=true")
            d = _json(body) if st == 200 else None
            if isinstance(d, dict) and d.get("bitcoin"):
                b = {"btc": (d.get("bitcoin") or {}).get("usd_24h_change"), "sol": (d.get("solana") or {}).get("usd_24h_change")}
                store.src_put("backdrop", b)
    except Exception:
        b = None
    load_signals(store)
    wu_mod.BACKDROP.clear()
    wu_mod.BACKDROP.update(b or {})
    return b or {}


def _comps(t: dict, comps: list[dict], cap) -> list[dict]:
    """Real comparables from this scan: same theme, bigger market cap (2x to 100x), nearest first."""
    th = t.get("theme")
    if not cap or not th or re.match(r"other|unthemed", th, re.I):
        return []
    out = [c for c in comps if c.get("theme") == th and c.get("cap") and 2 * cap <= c["cap"] <= 100 * cap and c.get("symbol") != t["symbol"]]
    out.sort(key=lambda c: c["cap"])
    seen, res = set(), []
    for c in out:
        if c["symbol"].upper() not in seen:
            seen.add(c["symbol"].upper()); res.append(c)
    return res[:2]


def _cap_txt(c) -> str:
    return f"mcap {mc.fmt(c)}" if c else "mcap unknown"


def _thesis(t, rec, jup, tw, fresh_tw, nw, h, hint_risk, strength, cw, comps, copycats, cap, liq, v1, now, tweets, vm=None) -> dict:
    sym = t["symbol"]
    m = t.get("metrics") or {}
    age_h = t.get("age_h")
    # the play: one line
    ref = None
    if tw:
        ref = "the post it cites"
    elif nw:
        ref = _q(nw["title"], 70)
    elif h and h.get("level") == "strong" and h.get("story") and not hint_risk:
        ref = _q(_first_sentence(h["story"], 80), 80)
    elif cw:
        ref = cw["phrase"]
    if strength in ("STRONG", "EMERGING") and ref:
        play = f"${sym} is the play on it"
        if vm and vm["role"] in ("vamp", "og"):           # the story line already says Vamp / OG
            play += "."
        else:
            play += (f", and it is the only coin with this name in today's scan." if copycats == 0 else f", with {copycats} copycat{'s' if copycats != 1 else ''} of the name in today's scan.")
    elif strength == "THIN":
        play = f"${sym} has a name and some links but no confirmed catalyst: a momentum play until a real story shows up."
    else:
        play = f"No clear play: ${sym} is only price action right now, with no story behind it."
    # why it can run
    why = []
    chg, bh = t.get("chg_h1"), m.get("buy_ratio_1h")
    if jup and jup.get("organic_label") in ("medium", "high"):
        why.append(f"Real attention: Jupiter rates the trading as {jup['organic_label']} organic (score {jup['organic']:.0f})" + (f", with {jup['organic_buyers_1h']} organic buyers in the last hour." if jup.get("organic_buyers_1h") else "."))
    if v1 and liq:
        why.append(f"{mc.fmt(v1)} traded in the last hour against {mc.fmt(liq)} of liquidity" + (f", {bh * 100:.0f}% of trades are buys." if bh else "."))
    if vm and vm["role"] == "og":
        why.append(f"First mover: it launched first on this story, so the holders and chart of the original are here ({len(vm['copies'])} vamp{' follows' if len(vm['copies']) == 1 else 's follow'}).")
    hold = jup.get("holders") or (t.get("enrich") or {}).get("holder_count")
    hc = jup.get("holder_change_1h") if jup else None
    if hc is not None and (hc > 500 or (age_h or 0) < 2):
        hc = None
    if hold:
        why.append(f"{int(hold):,} holders" + (f", {hc:+.0f}% in the last hour." if hc is not None and abs(hc) >= 1 else "."))
    cs = _comps(t, comps, cap)
    if cs:
        why.insert(min(1, len(why)), "Comparables in the same theme: " + ", ".join(f"{c['symbol']} {mc.fmt(c['cap'])}" for c in cs) + f". Reaching the nearer one is {cs[0]['cap'] / cap:.1f}x from here. A reference, not a promise.")
    # what must happen next
    nxt = []
    if cap:
        nxt.append(f"Market cap holds and clears {mc.fmt(cap * 1.5)} (+50%) without liquidity draining.")
    if v1:
        nxt.append(f"Volume stays at or above {mc.fmt(v1)} an hour.")
    if hold:
        nxt.append(f"Holders pass {int(hold * 1.25):,} (+25%).")
    if strength == "NONE" or not tw and not nw:
        nxt.append("A real catalyst appears: a post from a known account, or a news story.")
    elif tw:
        nxt.append("Follow-through within 24h: more posts, a KOL repost or news coverage.")
    # what kills it
    kills = []
    if liq:
        kills.append(f"Liquidity falls below {mc.fmt(liq * 0.6)} (60% of now) or is pulled.")
    if cap:
        kills.append(f"Price falls 40% from here (market cap under {mc.fmt(cap * 0.6)}).")
    a = (jup or {}).get("audit") or {}
    if a.get("dev_pct") and a["dev_pct"] >= 5:
        kills.append(f"The dev wallet still holds {a['dev_pct']:.0f}% and sells.")
    if a.get("dev_mints") and a["dev_mints"] >= 3:
        kills.append(f"The dev has launched {a['dev_mints']} tokens: a serial launcher can dump again.")
    if a.get("suspicious"):
        kills.append("Jupiter flags this token as suspicious.")
    if hint_risk and h:
        kills.append(f"Narrative watch: {_first_sentence(h.get('risk_text') or h.get('story') or '', 110)}")
    kills.append("The story fades: no new post or headline in 48h." if strength in ("STRONG", "EMERGING") else "No story ever shows up, so the move stays pure price action.")
    if vm and vm["role"] == "vamp":
        o = vm["og"]
        kills.insert(0, f"Attention flows to the OG: ${o['symbol']} ({_cap_txt(o.get('cap'))}) launched first, so the crowd, the liquidity and the chart tend to stay with it.")
    elif vm and vm["role"] == "og":
        kills.insert(min(2, len(kills)), f"Vamps split the attention: {len(vm['copies'])} {'copies' if len(vm['copies']) != 1 else 'copy'} launched after it.")
    elif copycats:
        kills.append(f"Copycats split the attention ({copycats} with the same name in today's scan).")
    return {"play": play, "why": why[:5], "next": nxt[:4], "kills": kills[:5], "comps": cs}


def apply_viral(r: dict, v: dict | None) -> int:
    """Move a coin to the Viral theme when its story evidence says so. A coin with a keyword theme only moves with 2+ trending signals; an unthemed
    coin moves with one. Works on scanner rows and dashboard rows alike. -> 1 when the theme changed."""
    if not v or not v.get("is") or r.get("theme") == VIRAL:
        return 0
    cur = r.get("theme")
    if cur not in (None, OTHER) and len(v.get("signals") or []) < 2:
        return 0
    r["keyword_theme"] = cur
    r["theme"], r["themes"], r["theme_evidence"] = VIRAL, [VIRAL], [v["reason"]]
    return 1


def apply_evidence_theme(r: dict, et: dict | None) -> int:
    """The story evidence (cited post, headlines, site) decides the theme when it points clearly at one; the name keywords stay a fallback. -> 1 if changed."""
    if not et or r.get("theme") == et["theme"]:
        return 0
    r["keyword_theme"] = r.get("keyword_theme") or r.get("theme")
    r["theme"], r["themes"], r["theme_evidence"] = et["theme"], [et["theme"]], [et["reason"]]
    return 1
