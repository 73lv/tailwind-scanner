"""Curated X watchlist: recent posts from a fixed list of accounts, matched to coins.

A mention is a post that names this coin by contract address, $TICKER, or a
multi-word name. A catalyst is a watchlist post whose distinctive key phrase
matches the coin's name or theme even if the coin itself is not named
(Elon posts about quantum security -> a quantum coin).

Uses X API v2 recent search with X_BEARER_TOKEN (never logged or printed).
Account timelines are fetched in batched `from:a OR from:b` queries under the
512-character query limit and cached for 6 hours, so one scan makes only a
few requests. Without a token the module no-ops: empty evidence and the
status line 'X watchlist: needs X API key'.
"""
from __future__ import annotations
import os, re, json, urllib.parse
from datetime import datetime, timezone, timedelta
from . import confirm

# 49 handles. Grouped the way Adam's list is maintained.
WATCH_ACCOUNTS = (
    # Breaking/viral news
    "Breaking911", "nypost", "DailyLoud", "unusual_whales", "MarioNawfal",
    "spectatorindex", "KobeissiLetter", "CollinRugg", "zerohedge", "DegenerateNews",
    # Pop culture
    "PopCrave", "TMZ", "Dexerto",
    # People whose posts get coined
    "elonmusk", "realDonaldTrump", "cz_binance", "sama", "MrBeast", "kanyewest", "JeffBezos",
    # Elon/Bezos orbit
    "cb_doge", "SpaceX", "Tesla", "blueorigin",
    # AI and tech
    "OpenAI", "AnthropicAI", "grok", "nvidia", "testingcatalog",
    # Crypto news
    "WatcherGuru", "WuBlockchain", "solana", "Cointelegraph",
    # Viral/memes/animals
    "AMAZlNGNATURE", "dodo", "Yoda4ever", "pubity", "historyinmemes",
    "FearedBuck", "NoContextHumans", "AutismCapital", "kirawontmiss",
    # Prediction markets
    "Polymarket",
    # Memecoin/on-chain
    "Pumpfun", "a1lon9", "blknoiz06", "lookonchain", "MustStopMurad", "CryptoWizardd",
)
WATCH_SET = {h.lower() for h in WATCH_ACCOUNTS}

MAX_QUERY = 512
LOOKBACK_H = 48
TTL = 6 * 3600
FAIL_TTL = 20 * 60
NEEDS_KEY = "X watchlist: needs X API key"

# Words that never make a catalyst match on their own (generic English + crypto filler).
STOP = set("""
    a an the and or but if as at by for from in into of on off to up with without about after before
    over under again just now then than so very more most other some any each all both few many much
    this that these those it its it's i we you they he she his her their our my me us them is are was
    were be been being do does did have has had will would can could should may might must
    today tonight yesterday tomorrow week month year time people world new first last next
    like want need say says said get got make made go going went come came see saw look looking
    know think thought love good great big real true right still even back out here there
    post tweet video clip photo news breaking alert update live watch check
    crypto cryptocurrency coin coins token tokens solana sol meme memecoin pump pumpfun
    defi nft blockchain onchain bitcoin ethereum btc eth usd market markets trading trade
    launch launched justinu buy sell moon gem rocket
""".split()) | confirm.COMMON

STATE: dict = {"posts": [], "status": {}}


def watch_queries(accounts=None, limit: int = MAX_QUERY) -> list[str]:
    """Batch `from:handle` ORs so each query (plus the retweet filter) stays under `limit` characters."""
    accounts = list(accounts or WATCH_ACCOUNTS)
    def q(handles: list[str]) -> str:
        return "(" + " OR ".join(f"from:{h}" for h in handles) + ") -is:retweet"
    batches, cur = [], []
    for h in accounts:
        trial = cur + [h]
        if cur and len(q(trial)) > limit:
            batches.append(q(cur))
            cur = [h]
        else:
            cur = trial
    if cur:
        batches.append(q(cur))
    return batches


def mention_why(text: str, name: str | None, symbol: str | None, mint: str | None) -> str | None:
    """CA, $TICKER, or a multi-word name. Bare tickers and generic single-word names never match."""
    if not text:
        return None
    if mint and len(mint) >= 32 and mint in text:
        return "contract address"
    sym = (symbol or "").strip()
    if sym and re.search(rf"(?<![A-Za-z0-9])\${re.escape(sym)}(?![A-Za-z0-9])", text, re.I):
        return f"cashtag ${sym}"
    nm = (name or "").strip()
    if nm and " " in nm and re.search(rf"(?<![A-Za-z0-9]){re.escape(nm)}(?![A-Za-z0-9])", text, re.I):
        return f"name “{name}”"
    return None


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", (text or "").lower())


def key_phrases(text: str) -> list[str]:
    """Distinctive phrases in a post, longest first. Stopwords and short generic words are dropped."""
    words = [w for w in _words(text) if w not in STOP and not w.isdigit()]
    out: list[str] = []
    for n in (3, 2):
        for i in range(len(words) - n + 1):
            out.append(" ".join(words[i:i + n]))
    for w in words:
        if len(w) >= 6:
            out.append(w)
    # unique, longest first
    seen, uniq = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def _coin_haystack(name: str | None, symbol: str | None, theme: str | None, keywords=None) -> str:
    parts = [name or "", theme or ""]
    if keywords:
        parts.extend(str(x) for x in keywords if x)
    # a distinctive ticker can be part of the theme match, but mention_why already handled $TICKER
    return " ".join(parts).lower()


def catalyst_why(text: str, name: str | None, symbol: str | None, theme: str | None = None,
                 keywords=None) -> str | None:
    """Key phrase in the post lines up with the coin's name or theme, and the post is not a mention."""
    if mention_why(text, name, symbol, None):
        return None
    hay = _coin_haystack(name, symbol, theme, keywords)
    if not hay.strip():
        return None
    hay_words = set(_words(hay)) - STOP
    for phrase in key_phrases(text):
        if " " in phrase:
            if phrase in hay or all(w in hay_words or w in hay for w in phrase.split()):
                return f"catalyst: {phrase}"
        elif phrase in hay_words or re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", hay):
            return f"catalyst: {phrase}"
    return None


def _item(post: dict, kind: str, why: str) -> dict:
    handle = post.get("handle") or "unknown"
    pid = post.get("id") or ""
    text = post.get("text") or ""
    ts = post.get("created_at") or post.get("ts")
    return {
        "provider": "x_watch",
        "label": f"X post by @{handle}",
        "kind": kind,
        "title": text[:200],
        "text": text,
        "url": f"https://x.com/{handle}/status/{pid}" if pid else None,
        "ts": ts,
        "created_at": ts,
        "source": f"@{handle}",
        "handle": handle,
        "id": pid,
        "likes": post.get("likes"),
        "views": post.get("views"),
        "why": why,
    }


def for_coin(c: dict, now: datetime | None = None, posts: list | None = None) -> dict:
    """Match cached watchlist posts to one coin. -> {mentions, catalysts}."""
    now = now or datetime.now(timezone.utc)
    posts = posts if posts is not None else STATE.get("posts") or []
    name, symbol, mint = c.get("name"), c.get("symbol"), c.get("token")
    theme = c.get("theme")
    kws = c.get("keywords") or []
    ev = c.get("theme_evidence") or []
    if isinstance(ev, list):
        for e in ev:
            if isinstance(e, dict) and e.get("kw"):
                kws.append(e["kw"])
            elif isinstance(e, str):
                kws.append(e)
    mentions, catalysts, seen = [], [], set()
    cutoff = now - timedelta(hours=LOOKBACK_H)
    for p in posts:
        pid = p.get("id")
        if pid and pid in seen:
            continue
        ts = p.get("created_at") or p.get("ts")
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            if dt < cutoff:
                continue
        except Exception:
            pass
        text = p.get("text") or ""
        why = mention_why(text, name, symbol, mint)
        if why:
            if pid:
                seen.add(pid)
            mentions.append(_item(p, "mention", why))
            continue
        cwhy = catalyst_why(text, name, symbol, theme, kws)
        if cwhy:
            if pid:
                seen.add(pid)
            catalysts.append(_item(p, "catalyst", cwhy))
    return {"mentions": mentions, "catalysts": catalysts}


def _parse_search(body) -> list[dict]:
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except Exception:
            return []
    if not isinstance(body, dict):
        return []
    users = {u.get("id"): u for u in (body.get("includes") or {}).get("users") or [] if isinstance(u, dict)}
    out = []
    for t in body.get("data") or []:
        if not isinstance(t, dict):
            continue
        u = users.get(t.get("author_id")) or {}
        handle = (u.get("username") or "").lstrip("@")
        if handle.lower() not in WATCH_SET and handle:
            # keep it only if it really came from the watchlist (API should already have filtered)
            continue
        if not handle:
            continue
        pm = t.get("public_metrics") or {}
        out.append({
            "id": str(t.get("id") or ""),
            "text": t.get("text") or "",
            "created_at": t.get("created_at"),
            "handle": handle,
            "name": u.get("name"),
            "likes": pm.get("like_count"),
            "views": pm.get("impression_count"),
        })
    return out


def _needs_key_status() -> dict:
    return {"ok": False, "n": 0, "why": "needs X API key", "line": NEEDS_KEY, "requests": 0}


def status_line() -> str:
    st = STATE.get("status") or {}
    return st.get("line") or (NEEDS_KEY if not st else f"X watchlist: {st.get('n', 0)} posts")


def _http(url: str, token: str) -> tuple[int, str]:
    return confirm._http_get(url, {"Authorization": f"Bearer {token}"}, 12.0)


def refresh(store=None, fetch: bool = True, now: datetime | None = None, env=None, http=None) -> dict:
    """Load recent watchlist posts into STATE. Cached 6h. No-ops without X_BEARER_TOKEN."""
    now = now or datetime.now(timezone.utc)
    env = env if env is not None else os.environ
    token = (env.get("X_BEARER_TOKEN") or "").strip()
    if not token:
        STATE.update({"posts": [], "status": _needs_key_status()})
        return STATE["status"]

    queries = watch_queries()
    cache_key = "sig:xwatch:v1"
    if store is not None:
        hit = store.src_get(cache_key, TTL)
        if hit is not None and isinstance(hit, dict) and "posts" in hit:
            STATE.update({"posts": hit["posts"], "status": {**hit.get("status", {}), "cached": True}})
            return STATE["status"]
        fail = store.src_get("sigfail:xwatch", FAIL_TTL)
        if fail is not None and not fetch:
            STATE.update({"posts": [], "status": {"ok": False, "n": 0, "why": fail.get("why") or "failed", "line": f"X watchlist: {fail.get('why') or 'failed'}", "requests": 0}})
            return STATE["status"]
        if not fetch:
            STATE.update({"posts": [], "status": {"ok": False, "n": 0, "why": "not fetched yet", "line": "X watchlist: not fetched yet", "requests": 0}})
            return STATE["status"]
    elif not fetch:
        STATE.update({"posts": [], "status": {"ok": False, "n": 0, "why": "not fetched yet", "line": "X watchlist: not fetched yet", "requests": 0}})
        return STATE["status"]

    getter = http or (lambda url: _http(url, token))
    start = (now - timedelta(hours=LOOKBACK_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    posts, reqs, errors = [], 0, []
    for q in queries:
        url = ("https://api.x.com/2/tweets/search/recent?max_results=100"
               + "&tweet.fields=created_at,public_metrics,author_id"
               + "&expansions=author_id&user.fields=username,name"
               + "&start_time=" + urllib.parse.quote(start)
               + "&query=" + urllib.parse.quote(q))
        try:
            st_code, body = getter(url)
        except Exception as e:
            errors.append(type(e).__name__)
            continue
        reqs += 1
        if st_code != 200 or not body:
            errors.append(f"HTTP {st_code}" if st_code else "unreachable")
            continue
        posts.extend(_parse_search(body))

    # de-dupe by id
    seen, uniq = set(), []
    for p in posts:
        if p["id"] and p["id"] not in seen:
            seen.add(p["id"])
            uniq.append(p)
        elif not p["id"]:
            uniq.append(p)

    if uniq or not errors:
        status = {"ok": True, "n": len(uniq), "why": None, "line": f"X watchlist: {len(uniq)} posts from {len(WATCH_ACCOUNTS)} accounts",
                  "requests": reqs, "queries": len(queries)}
        if store is not None:
            store.src_put(cache_key, {"posts": uniq, "status": status})
        STATE.update({"posts": uniq, "status": status})
        return status

    why = errors[0]
    status = {"ok": False, "n": 0, "why": why, "line": f"X watchlist: {why}", "requests": reqs}
    if store is not None:
        store.src_put("sigfail:xwatch", {"why": why})
    STATE.update({"posts": [], "status": status})
    return status
