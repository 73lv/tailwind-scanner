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

Without X_BEARER_TOKEN the module reads posts that Buidl (the main bot) pushes to POST /api/xwatch/ingest
(table xwatch_posts, last 48h). Same matching, same evidence shape; the status line is then
'X watchlist: fed by Buidl, last update <relative>'.

Relevance is strict: a post counts for a coin only when it clearly refers to that coin's subject (its $TICKER, its
contract address, its exact name, 2+ of its distinctive keywords, or a post pushed for that coin whose text still contains
at least one keyword). A popular post from a big account is never attached just because it is popular.
"""
from __future__ import annotations
import os, re, json, hmac, hashlib, time, urllib.parse, threading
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
    # Mainstream news wires (matches /workspace/watchlist/accounts.json, 57 accounts)
    "Reuters", "AP", "CNBC", "WSJ", "BBCWorld", "FoxNews", "CNN", "ABC",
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


GENERIC_KW = set("""coin coins token tokens sol solana pump pumpfun the and meme memes memecoin inu cat cats dog dogs ai official
    crypto community project base based launchpad bags launches vault wallet trade trading chart price market""".split())
_CAMEL = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


def _kw_ok(w: str) -> bool:
    return len(w) >= 4 and w not in STOP and w not in GENERIC_KW and not w.isdigit()


def coin_keywords(name: str | None, symbol: str | None = None, meta_kw: str | None = None, extra=None) -> list[str]:
    """The distinctive story words of a coin: from its name (CamelCase and hyphen parts too), its meta and lore keywords.
    Generic words ('coin', 'sol', 'pump', 'the', 'ai' alone) are dropped. Lowercase, de-duplicated, in order."""
    out: list[str] = []
    def add(w):
        w = str(w or "").lower().strip(" -_.,")
        if _kw_ok(w) and w not in out:
            out.append(w)
    for nm in (name,):
        raw = str(nm or "")
        for tok in re.findall(r"[A-Za-z0-9]+", raw):
            parts = _CAMEL.findall(tok)
            for w in (parts if len(parts) > 1 else [tok]):          # a glued CamelCase name contributes its words, not the slug
                add(w)
    for w in re.findall(r"[a-z0-9]+", str(meta_kw or "").lower()):
        add(w)
    for x in (extra or []):
        for w in re.findall(r"[a-z0-9]+", str(x or "").lower()):
            add(w)
    s = (symbol or "").lower()
    if len(s) >= 5:
        add(s)
    return out


def _text_words(text: str) -> set[str]:
    ws = set(_words(text))
    for w in list(ws):
        if "-" in w:
            ws.update(w.split("-"))
        if w.endswith("s") and len(w) > 4:
            ws.add(w[:-1])
    return ws


def keyword_hits(text: str, keywords) -> list[str]:
    ws = _text_words(text)
    return [k for k in dict.fromkeys(keywords or []) if k in ws]


def name_match(text: str, name: str | None) -> bool:
    """The coin's exact name: a multi-word name, or one distinctive word of 6+ letters ('Quantumlana'), on word boundaries."""
    nm = (name or "").strip()
    if not nm:
        return False
    single = " " not in nm
    if single and (len(nm) < 6 or nm.lower() in STOP or nm.lower() in GENERIC_KW):
        return False
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(nm)}(?![A-Za-z0-9])", text or "", re.I))


def relevance(text: str, name: str | None, symbol: str | None, mint: str | None, keywords=None, matched: bool = False) -> tuple[str, str] | None:
    """('mention'|'catalyst', why) when the post is clearly about this coin, else None."""
    if not text:
        return None
    w = mention_why(text, name, symbol, mint)
    if w:
        return "mention", w
    if name_match(text, name):
        return "mention", f"name “{name}”"
    hits = keyword_hits(text, keywords)
    if len(hits) >= 2:
        return "catalyst", "catalyst: " + " + ".join(hits[:3])
    if matched and hits:
        return "catalyst", f"catalyst: {hits[0]} (searched for this coin)"
    return None


def catalyst_why(text: str, name: str | None, symbol: str | None, theme: str | None = None,
                 keywords=None, matched: bool = False) -> str | None:
    """Strict: a post counts as a catalyst only with 2+ of the coin's distinctive keywords (or 1 when it was pushed for this coin).
    The coin's theme label alone never matches, and a mention (CA / $TICKER / name) is a mention, not a catalyst."""
    if mention_why(text, name, symbol, None) or name_match(text, name):
        return None
    r = relevance(text, name, symbol, None, coin_keywords(name, symbol, extra=keywords) if keywords is not None else coin_keywords(name, symbol), matched)
    return r[1] if r and r[0] == "catalyst" else None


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
        "url": post.get("url") or (f"https://x.com/{handle}/status/{pid}" if pid else None),
        "ts": ts,
        "created_at": ts,
        "source": f"@{handle}",
        "handle": handle,
        "id": pid,
        "likes": post.get("likes"),
        "views": post.get("views"),
        "why": why,
        "tier": "watchlist" if str(handle).lower() in WATCH_SET else "post",
        "matched_coin_id": post.get("matched_coin_id"),
        "query": post.get("query"),
    }


def for_coin(c: dict, now: datetime | None = None, posts: list | None = None) -> dict:
    """Match cached posts to one coin, strictly. -> {mentions, catalysts}.

    A post counts only when it clearly refers to this coin: its contract address, $TICKER, exact name, 2+ of its
    distinctive keywords, or (for a post pushed for this coin) 1 keyword. Watchlist handles first, then other accounts."""
    now = now or datetime.now(timezone.utc)
    posts = posts if posts is not None else STATE.get("posts") or []
    name, symbol, mint = c.get("name"), c.get("symbol"), c.get("token")
    extra = list(c.get("keywords") or [])
    kws = coin_keywords(name, symbol, c.get("meta_kw"), extra + [c.get("concept_word")])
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
        matched = bool(mint and p.get("matched_coin_id") == mint)
        r = relevance(p.get("text") or "", name, symbol, mint, kws, matched)
        if not r:
            continue
        if pid:
            seen.add(pid)
        (mentions if r[0] == "mention" else catalysts).append(_item(p, r[0], r[1]))
    rank = lambda it: 0 if it["tier"] == "watchlist" else 1          # watchlist accounts first
    mentions.sort(key=rank)
    catalysts.sort(key=rank)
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


def _rel(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def _refresh_ingested(store, env, now) -> dict:
    """No X API key: read the posts Buidl pushed to /api/xwatch/ingest. Without any (and the endpoint off) it is the old no-op."""
    db = getattr(store, "db", None)
    enabled = bool(ingest_token(env))
    posts, last = [], None
    if db is not None:
        try:
            posts = ingested(db, now)
            last = last_ingest(db)
        except Exception:
            posts = []
    if not enabled and not posts:
        STATE.update({"posts": [], "status": _needs_key_status()})
        return STATE["status"]
    when = _rel(now.timestamp() - last) if last else "none yet"
    status = {"ok": True, "n": len(posts), "why": None, "fed": True, "requests": 0,
              "line": f"X watchlist: fed by Buidl, last update {when}"}
    STATE.update({"posts": posts, "status": status})
    return status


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
        return _refresh_ingested(store, env, now)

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


# ============================================================================================================================
# Posts pushed by Buidl (POST /api/xwatch/ingest), X-search candidates, and the terms the checker searches for
# ============================================================================================================================
MAX_POSTS = 200
MAX_CANDIDATES = 50
MAX_THESES = 60
MAX_BODY = 512 * 1024
KEEP_H = 48
NEG_TTL = 6 * 3600
CAND_KEEP_D = 30
def _env_hours(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name) or default)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


THESIS_TTL_H = _env_hours("THESIS_TTL_H", 24)       # a written thesis is used on the card for 24 hours (env THESIS_TTL_H overrides); only clean coins get one written
THESIS_KEEP_H = _env_hours("THESIS_KEEP_H", max(48.0, THESIS_TTL_H * 2))     # kept on file longer than it is used, so the queue can say it expired
CALLS_KEEP_H = 24 * 7                  # first-call tags kept a week
MAX_LINE = 220
BANNED_THESIS = re.compile(r"(?i)meme\s*coin|memecoin|why now|holds if|dies if|\bvamp\b|Early:")
HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
ID_RE = re.compile(r"^[A-Za-z0-9_:\-]{1,40}$")
MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
URL_RE = re.compile(r"^https://(?:www\.)?(?:x|twitter)\.com/[A-Za-z0-9_/\-?=&.%]{1,200}$")

_DDL = """
CREATE TABLE IF NOT EXISTS xwatch_posts(id TEXT PRIMARY KEY, handle TEXT, text TEXT, created_at TEXT, url TEXT, likes INTEGER, views INTEGER,
  matched_coin_id TEXT, query TEXT, received_at REAL);
CREATE INDEX IF NOT EXISTS ix_xwatch_posts_ts ON xwatch_posts(created_at);
CREATE TABLE IF NOT EXISTS xwatch_state(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS xwatch_candidates(address TEXT PRIMARY KEY, ticker TEXT, post_id TEXT, handle TEXT, text TEXT, url TEXT, created_at TEXT,
  received_at REAL, status TEXT DEFAULT 'new', processed_at REAL, note TEXT);
CREATE TABLE IF NOT EXISTS xwatch_theses(address TEXT PRIMARY KEY, lines TEXT, post_url TEXT, handle TEXT, received_at REAL);
CREATE TABLE IF NOT EXISTS xwatch_calls(address TEXT PRIMARY KEY, handle TEXT, url TEXT, created_at TEXT, received_at REAL);
"""


def ensure_tables(db) -> None:
    db.executescript(_DDL)


def mirror_path(db_path: str) -> str:
    """JSON next to the SQLite file (same place as calls_subs.json). Wiped with the disk on a free-plan Render deploy."""
    return os.path.join(os.path.dirname(os.path.abspath(db_path)) or ".", "xwatch_feed.json")


def _rows(db, sql):
    cur = db.execute(sql)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def dump_mirror(db, path: str | None) -> None:
    """Write theses, posts, candidates and first-call records to the mirror file. No-op without a path."""
    if not path:
        return
    ensure_tables(db)
    payload = {
        "theses": _rows(db, "SELECT address,lines,post_url,handle,received_at FROM xwatch_theses"),
        "posts": _rows(db, "SELECT id,handle,text,created_at,url,likes,views,matched_coin_id,query,received_at FROM xwatch_posts"),
        "candidates": _rows(db, "SELECT address,ticker,post_id,handle,text,url,created_at,received_at,status,processed_at,note FROM xwatch_candidates"),
        "calls": _rows(db, "SELECT address,handle,url,created_at,received_at FROM xwatch_calls"),
    }
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, path)


def load_mirror(db, path: str | None) -> dict:
    """Restore the xwatch feed from the JSON mirror into an empty (or partial) SQLite store. Returns counts per table."""
    out = {"theses": 0, "posts": 0, "candidates": 0, "calls": 0}
    if not path or not os.path.isfile(path):
        return out
    ensure_tables(db)
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception:
        return out
    if not isinstance(data, dict):
        return out

    def _ins(table, cols, rows, or_clause="OR IGNORE"):
        n = 0
        q = f"INSERT {or_clause} INTO {table}({','.join(cols)}) VALUES({','.join('?'*len(cols))})"
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            vals = [row.get(c) for c in cols]
            if vals[0] in (None, ""):
                continue
            try:
                db.execute(q, vals)
                n += 1
            except Exception:
                continue
        return n

    out["theses"] = _ins("xwatch_theses", ["address", "lines", "post_url", "handle", "received_at"], data.get("theses"))
    out["posts"] = _ins("xwatch_posts", ["id", "handle", "text", "created_at", "url", "likes", "views", "matched_coin_id", "query", "received_at"], data.get("posts"))
    out["candidates"] = _ins("xwatch_candidates", ["address", "ticker", "post_id", "handle", "text", "url", "created_at", "received_at", "status", "processed_at", "note"], data.get("candidates"))
    out["calls"] = _ins("xwatch_calls", ["address", "handle", "url", "created_at", "received_at"], data.get("calls"))
    if any(out.values()):
        db.commit()
    return out


def ingest_token(env=None) -> str:
    return ((env if env is not None else os.environ).get("XWATCH_INGEST_TOKEN") or "").strip()


def ingest_enabled(env=None) -> bool:
    return bool(ingest_token(env))


def check_token(given: str | None, env=None) -> bool:
    """Constant-time compare against XWATCH_INGEST_TOKEN. False when the env var is unset (endpoint disabled) or the header is missing/wrong."""
    want = ingest_token(env)
    if not want or not given:
        return False
    return hmac.compare_digest(hashlib.sha256(want.encode()).digest(), hashlib.sha256(str(given).strip().encode()).digest())


def _parse_ts(s) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _int(x):
    try:
        v = int(x)
        return v if v >= 0 else None
    except (TypeError, ValueError):
        return None



def sanitize_text(s, max_len: int | None = None) -> str:
    """Strip lone UTF-16 surrogates (e.g. half an emoji cut by truncation) so SQLite/UTF-8 writes cannot crash.
    Truncation happens only after cleaning, then again after the slice, so a cut cannot leave a half-character."""
    if s is None:
        return ""
    if not isinstance(s, str):
        s = str(s)
    s = re.sub(r"[\ud800-\udfff]", "", s)
    if max_len is not None:
        s = s[:max_len]
        s = re.sub(r"[\ud800-\udfff]", "", s)
    return s


def sanitize_incoming(obj):
    """Walk a posts/candidates/theses payload and strip lone surrogates from every string."""
    if isinstance(obj, str):
        return sanitize_text(obj)
    if isinstance(obj, list):
        return [sanitize_incoming(x) for x in obj]
    if isinstance(obj, dict):
        return {(sanitize_text(k) if isinstance(k, str) else k): sanitize_incoming(v) for k, v in obj.items()}
    return obj


def _try_row(db, fn) -> bool:
    """Run one row's work. A failure (including a UnicodeEncodeError on bind) is contained so the rest of the batch can commit."""
    try:
        fn()
        return True
    except Exception:
        return False


def clean_post(p, now: datetime) -> dict | None:
    """One validated post from the body, or None. Any handle is accepted (watchlist handles are tagged later by tier)."""
    if not isinstance(p, dict):
        return None
    pid = sanitize_text(p.get("id") or "").strip()
    handle = sanitize_text(p.get("handle") or "").strip().lstrip("@")
    text = p.get("text")
    if not isinstance(text, str):
        return None
    text = sanitize_text(text, 1500).strip()
    if not ID_RE.match(pid) or not HANDLE_RE.match(handle) or not text:
        return None
    ts = _parse_ts(p.get("created_at"))
    if ts is None or ts < now - timedelta(hours=KEEP_H):
        return None
    ts = min(ts, now)
    raw_url = sanitize_text(p.get("url")) if isinstance(p.get("url"), str) else ""
    url = raw_url if raw_url and URL_RE.match(raw_url) else (f"https://x.com/{handle}/status/{pid}" if pid.isdigit() else None)
    mc = p.get("matched_coin_id")
    mc = sanitize_text(mc).strip() if isinstance(mc, str) else ""
    q = sanitize_text(p.get("query"), 200) if p.get("query") else ""
    return {"id": pid, "handle": handle, "text": text, "created_at": ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "url": url,
            "likes": _int(p.get("likes")), "views": _int(p.get("views")),
            "matched_coin_id": mc if MINT_RE.match(mc) else None,
            "query": q or None}


def clean_candidate(c, now: datetime) -> dict | None:
    if not isinstance(c, dict):
        return None
    addr = sanitize_text(c.get("address") or "").strip()
    if not MINT_RE.match(addr):
        return None
    handle = sanitize_text(c.get("handle") or "").strip().lstrip("@")
    pid = sanitize_text(c.get("post_id") or "").strip()
    ticker = re.sub(r"[^A-Za-z0-9_$]", "", sanitize_text(c.get("ticker") or "").lstrip("$"))[:20] or None
    ts = _parse_ts(c.get("created_at")) or now
    if ts < now - timedelta(hours=KEEP_H):
        return None
    ts = min(ts, now)
    text = sanitize_text(c.get("text") if isinstance(c.get("text"), str) else "", 1500).strip()
    if not pid or not ID_RE.match(pid):
        pid = "cand:" + addr[:20]
    raw_url = sanitize_text(c.get("url")) if isinstance(c.get("url"), str) else ""
    url = raw_url if raw_url and URL_RE.match(raw_url) else (f"https://x.com/{handle}/status/{pid}" if handle and pid.isdigit() and HANDLE_RE.match(handle) else None)
    return {"address": addr, "ticker": ticker, "post_id": pid, "handle": handle if HANDLE_RE.match(handle) else None, "text": text,
            "url": url, "created_at": ts.strftime("%Y-%m-%dT%H:%M:%SZ")}


def _set_state(db, k: str, v) -> None:
    db.execute("INSERT OR REPLACE INTO xwatch_state(k,v) VALUES(?,?)", (k, str(v)))


def last_ingest(db) -> float | None:
    r = db.execute("SELECT v FROM xwatch_state WHERE k='last_ingest'").fetchone()
    try:
        return float(r[0]) if r else None
    except (TypeError, ValueError):
        return None


def prune(db, now: datetime) -> int:
    cut = (now - timedelta(hours=KEEP_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    n = db.execute("DELETE FROM xwatch_posts WHERE created_at < ?", (cut,)).rowcount
    db.execute("DELETE FROM xwatch_candidates WHERE received_at < ?", (now.timestamp() - CAND_KEEP_D * 86400,))
    db.execute("DELETE FROM xwatch_theses WHERE received_at < ?", (now.timestamp() - THESIS_KEEP_H * 3600,))
    db.execute("DELETE FROM xwatch_theses WHERE lower(lines) LIKE '%no clear story%' OR lower(lines) LIKE '%researching%'")      # placeholders left from before they were rejected
    return n or 0


def _upsert_post(db, p: dict, now: datetime) -> None:
    db.execute("INSERT INTO xwatch_posts(id,handle,text,created_at,url,likes,views,matched_coin_id,query,received_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
               "ON CONFLICT(id) DO UPDATE SET handle=excluded.handle, text=excluded.text, created_at=excluded.created_at, url=excluded.url, likes=excluded.likes, "
               "views=excluded.views, matched_coin_id=COALESCE(excluded.matched_coin_id, xwatch_posts.matched_coin_id), query=COALESCE(excluded.query, xwatch_posts.query), "
               "received_at=excluded.received_at",
               (p["id"], p["handle"], p["text"], p["created_at"], p["url"], p["likes"], p["views"], p["matched_coin_id"], p["query"], now.timestamp()))


def ingest(db, posts, candidates=None, now: datetime | None = None, theses=None, path: str | None = None) -> dict:
    """Validate and store a push from Buidl. Posts upsert by id (last 48h kept). Candidates (X-found contract addresses) are queued for the next
    scan; each one also stores its post so the coin gets it as evidence. Optional `theses` (up to 60) are handwritten lines for a coin, stored
    by mint address for THESIS_TTL_H (24) hours. Placeholder / no-story lines are rejected per entry (counted in theses.rejected) and never replace a stored thesis. The caller has already enforced the 200 / 50 / 60 / 512KB limits."""
    now = now or datetime.now(timezone.utc)
    ensure_tables(db)
    posts, candidates, theses = sanitize_incoming(posts), sanitize_incoming(candidates), sanitize_incoming(theses)
    ok = bad = 0
    for p in posts or []:
        bucket = {"ok": False, "valid": False}
        def _do_post(p=p, bucket=bucket):
            cp = clean_post(p, now)
            if not cp:
                return
            bucket["valid"] = True
            _upsert_post(db, cp, now)
            if cp.get("matched_coin_id"):
                record_call(db, cp["matched_coin_id"], cp.get("handle"), cp.get("created_at"), cp.get("url"), now)
            bucket["ok"] = True
        if _try_row(db, _do_post) and bucket["ok"]:
            ok += 1
        else:
            bad += 1
    c_new = c_dup = c_bad = 0
    for c in candidates or []:
        bucket = {"kind": None}
        def _do_cand(c=c, bucket=bucket):
            cc = clean_candidate(c, now)
            if not cc:
                return
            row = db.execute("SELECT status, processed_at FROM xwatch_candidates WHERE address=?", (cc["address"],)).fetchone()
            if row:
                bucket["kind"] = "dup"
                if row[0] in ("not_found", "out_of_range") and now.timestamp() - (row[1] or 0) >= NEG_TTL:     # the negative cache is over: look again
                    db.execute("UPDATE xwatch_candidates SET status='new' WHERE address=?", (cc["address"],))
            else:
                db.execute("INSERT INTO xwatch_candidates(address,ticker,post_id,handle,text,url,created_at,received_at,status) VALUES(?,?,?,?,?,?,?,?, 'new')",
                           (cc["address"], cc["ticker"], cc["post_id"], cc["handle"], cc["text"], cc["url"], cc["created_at"], now.timestamp()))
                bucket["kind"] = "new"
            record_call(db, cc["address"], cc.get("handle"), cc.get("created_at"), cc.get("url"), now)
            if cc["handle"] and cc["text"]:                                     # the post that carries the address is the coin's evidence (matches by CA)
                sp = clean_post({"id": cc["post_id"], "handle": cc["handle"], "text": cc["text"], "created_at": cc["created_at"], "url": cc["url"], "matched_coin_id": cc["address"]}, now)
                if sp:
                    _upsert_post(db, sp, now)
        if not _try_row(db, _do_cand) or bucket["kind"] is None:
            c_bad += 1
        elif bucket["kind"] == "new":
            c_new += 1
        else:
            c_dup += 1
    from . import pumpdisc
    t_ok = t_bad = t_replaced = t_nomatch = 0
    for item in theses or []:
        bucket = {"ok": False, "replaced": False, "nomatch": False}
        def _do_th(item=item, bucket=bucket):
            ct = clean_thesis(item, now)
            if not ct:
                return
            from . import pumpdisc
            if pumpdisc.thesis_rule_on() and not pumpdisc.thesis_matches(pumpdisc.x_link(db, ct["address"], fetch=True), ct["handle"], ct["post_url"]):
                bucket["nomatch"] = True
                return
            prev = db.execute("SELECT received_at FROM xwatch_theses WHERE address=?", (ct["address"],)).fetchone()
            db.execute("INSERT INTO xwatch_theses(address,lines,post_url,handle,received_at) VALUES(?,?,?,?,?) "
                       "ON CONFLICT(address) DO UPDATE SET lines=excluded.lines, post_url=excluded.post_url, handle=excluded.handle, received_at=excluded.received_at",
                       (ct["address"], json.dumps(ct["lines"]), ct["post_url"], ct["handle"], now.timestamp()))
            bucket["ok"] = True
            bucket["replaced"] = bool(prev)
        if _try_row(db, _do_th) and bucket["ok"]:
            t_ok += 1
            if bucket["replaced"]:
                t_replaced += 1
        else:
            t_bad += 1
            t_nomatch += 1 if bucket["nomatch"] else 0
    _set_state(db, "last_ingest", now.timestamp())
    pruned = prune(db, now)
    db.commit()
    try:
        dump_mirror(db, path)
    except Exception:
        pass
    return {"ok": True, "accepted": ok, "rejected": bad, "pruned": pruned,
            "candidates": {"new": c_new, "duplicate": c_dup, "invalid": c_bad},
            "theses": {"accepted": t_ok, "rejected": t_bad, "replaced": t_replaced, **({"not_from_pump_x_link": t_nomatch} if pumpdisc.thesis_rule_on() else {})}}


def ingested(db, now: datetime | None = None) -> list[dict]:
    """Posts of the last 48h, newest first, in the shape _parse_search returns (plus url / matched_coin_id / query)."""
    now = now or datetime.now(timezone.utc)
    ensure_tables(db)
    cut = (now - timedelta(hours=KEEP_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = db.execute("SELECT id,handle,text,created_at,url,likes,views,matched_coin_id,query FROM xwatch_posts WHERE created_at >= ? ORDER BY created_at DESC LIMIT 3000", (cut,)).fetchall()
    return [{"id": r[0], "handle": r[1], "text": r[2], "created_at": r[3], "url": r[4], "likes": r[5], "views": r[6], "matched_coin_id": r[7], "query": r[8]} for r in rows]


def status(db, env=None, now: datetime | None = None) -> dict:
    """GET /api/xwatch/status (no auth): {enabled, posts_48h, last_ingest_at, candidates_*}."""
    now = now or datetime.now(timezone.utc)
    ensure_tables(db)
    cut = (now - timedelta(hours=KEEP_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    n = db.execute("SELECT COUNT(*) FROM xwatch_posts WHERE created_at >= ?", (cut,)).fetchone()[0]
    last = last_ingest(db)
    cnt = dict(db.execute("SELECT status, COUNT(*) FROM xwatch_candidates GROUP BY status").fetchall())
    total = sum(cnt.values())
    return {"enabled": ingest_enabled(env), "posts_48h": n,
            "last_ingest_at": datetime.fromtimestamp(last, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if last else None,
            "candidates_received": total, "added": cnt.get("added", 0), "out_of_range": cnt.get("out_of_range", 0),
            "not_found": cnt.get("not_found", 0), "pending": cnt.get("new", 0)}


def terms_for(sigs: list[dict], limit: int = 30) -> list[dict]:
    """The terms Buidl searches X for: the shown coins (in range, clean first), each with its distinctive story words."""
    from . import writeup
    ranked = sorted([s for s in sigs if s.get("token")], key=lambda s: bool(s.get("junk") or (s.get("card") or {}).get("junk")))
    out = []
    for s in ranked[:limit]:
        card = s.get("card") if isinstance(s.get("card"), dict) else {}
        lore = card.get("lore") or s.get("lore_view") or s.get("lore") or {}
        lore = lore if isinstance(lore, dict) else {}
        wa = lore.get("wu_args") if isinstance(lore.get("wu_args"), dict) else {}
        meta = wa.get("meta") or ({"kw": lore["meta"]} if lore.get("meta") else None)
        name = s.get("name") or card.get("name") or s.get("symbol")
        label = writeup.humanize_meta(meta, name) if meta else None
        kws = coin_keywords(name, s.get("symbol"), (meta or {}).get("kw") if meta else None, [label])      # website / token-page words are not search terms

        out.append({"coin_id": s["token"], "ticker": s.get("symbol"), "name": name, "meta": label, "keywords": kws[:10]})
    return out


def clean_thesis(item, now: datetime | None = None) -> dict | None:
    """One handwritten thesis from the ingest body, or None if it fails validation.

    {coin_id or address, lines: [1-3 strings], post_url?, handle?}. Lines are lowercased, stripped,
    at most 220 characters, and must not contain the banned phrases. A placeholder ("no clear story on x yet...", "researching...", or only generic buying lines) is rejected."""
    if not isinstance(item, dict):
        return None
    addr = sanitize_text(item.get("coin_id") or item.get("address") or "").strip()
    if not MINT_RE.match(addr):
        return None
    raw = item.get("lines")
    if not isinstance(raw, list) or not (1 <= len(raw) <= 3):
        return None
    lines = []
    for L in raw:
        if not isinstance(L, str):
            return None
        t = " ".join(sanitize_text(L).split()).lower().strip()
        if not t or len(t) > MAX_LINE or BANNED_THESIS.search(t):
            return None
        lines.append(t)
    from . import writeup as wu_mod
    if wu_mod.is_placeholder_thesis(lines):
        return None
    handle = sanitize_text(item.get("handle") or "").strip().lstrip("@")
    url = item.get("post_url")
    url = sanitize_text(url) if isinstance(url, str) else ""
    url = url if url and URL_RE.match(url) else None
    return {"address": addr, "lines": lines, "post_url": url, "handle": handle if HANDLE_RE.match(handle) else None}


def written_of(db, address: str, now: datetime | None = None) -> dict | None:
    """The last handwritten thesis for this mint, even if it has expired. None if there is none."""
    now = now or datetime.now(timezone.utc)
    ensure_tables(db)
    row = db.execute("SELECT lines, post_url, handle, received_at FROM xwatch_theses WHERE address=?", (address,)).fetchone()
    if not row:
        return None
    try:
        lines = json.loads(row[0])
    except Exception:
        return None
    if not isinstance(lines, list) or not lines:
        return None
    from . import writeup as wu_mod
    if wu_mod.is_placeholder_thesis([str(x) for x in lines]):      # a stored placeholder is not a thesis: never used on a card, never counted as written
        return None
    from . import pumpdisc                                          # only theses from the coin's own pump.fun X link count (no fetch here)
    if pumpdisc.thesis_rule_on() and not pumpdisc.thesis_matches(pumpdisc.x_link(db, address, fetch=False), row[2], row[1]):
        return None
    age = now.timestamp() - float(row[3] or 0)
    return {"address": address, "lines": [str(x) for x in lines[:3]], "post_url": row[1], "handle": row[2],
            "received_at": float(row[3] or 0), "age_s": round(age),
            # overview / detail pass the scan time as `now`; a thesis pushed after that scan has a negative age but is the newest one, so it counts as fresh
            "fresh": age < THESIS_TTL_H * 3600}


def written_for(db, address: str, now: datetime | None = None) -> dict | None:
    """The handwritten thesis for this mint when it is still under THESIS_TTL_H (24) hours old."""
    rec = written_of(db, address, now)
    return rec if rec and rec["fresh"] else None


def apply_written(lv: dict, token: str, db, now: datetime | None = None) -> str:
    """If a fresh, real handwritten thesis exists, put it on lv['writeup'] and return 'written'; otherwise 'template'. A placeholder never overwrites the card."""
    rec = written_for(db, token, now)
    if not isinstance(lv, dict):
        return "template"
    wu = lv.get("writeup")
    if not isinstance(wu, dict):                                # a missing or empty write-up is fine: the written lines fill it
        wu = lv["writeup"] = {}
    if rec:
        from . import writeup as wu_mod
        lines = rec["lines"]
        th = " ".join(lines)
        wu["thesis_lines"] = list(lines)
        wu["thesis"] = th
        wu["thesis_short"] = wu_mod.thesis_short(th)
        wu["first"] = wu["thesis_short"]
        wu["narrative"] = th
        if isinstance(lv.get("story"), list):
            lv["story"] = [th]
        lv["thesis_source"] = "written"
        lv["written_age_s"] = rec["age_s"]
        return "written"
    lv["thesis_source"] = "template"
    return "template"


def _queue_posts(s: dict) -> list[dict]:
    """X posts already tied to the coin (Show more extras), as {handle, text, url}."""
    more = ((s.get("card") or {}).get("more") or {}) if isinstance(s.get("card"), dict) else {}
    out, seen = [], set()
    for p in more.get("posts") or []:
        if not isinstance(p, dict):
            continue
        url = p.get("url") or ""
        key = url or (p.get("handle"), (p.get("text") or "")[:80])
        if key in seen:
            continue
        seen.add(key)
        out.append({"handle": p.get("handle"), "text": p.get("text") or p.get("label") or "", "url": url or None})
    return out[:8]


def thesis_queue(sigs: list[dict], db, now: datetime | None = None, fetch_budget: int = 10) -> list[dict]:
    """Non-junk coins in every cap tier that have their own X link on pump.fun (pump_x_url), with the numbers a writer needs, plus whether a
    handwritten thesis is already on file. The pump.fun X link is the ONLY thesis source: no X-search posts, website or news text."""
    now = now or datetime.now(timezone.utc)
    ensure_tables(db)
    out, cand_, links_ = [], [], {}
    for s in sigs:
        if s.get("junk") or (s.get("card") or {}).get("junk"):
            continue
        addr = s.get("token") or s.get("ca")
        if not addr:
            continue
        links_.setdefault(addr, None)
        cand_.append((s, addr))
    from . import pumpdisc
    rule = pumpdisc.thesis_rule_on()
    links_ = pumpdisc.x_links(db, list(links_), fetch_budget=fetch_budget) if rule else {}
    for s, addr in cand_:
        link = s.get("pump_x_url") or links_.get(addr)
        if rule and not link:
            continue
        rec = written_of(db, addr, now)
        out.append({
            "address": addr,
            "ticker": s.get("symbol"),
            "name": s.get("name") or (s.get("card") or {}).get("name") or s.get("symbol"),
            "band": s.get("band") or "low",
            "mcap": s.get("cap_usd"),
            "cap_kind": s.get("cap_kind"),
            "liquidity": s.get("liq"),
            "buys_h1": s.get("buys_h1"),
            "sells_h1": s.get("sells_h1"),
            "vol_h1": s.get("vol_h1"),
            "chg_h1": s.get("chg_h1"),
            "theme": s.get("theme"),
            **({"pump_x_url": link, "source_rule": "write the thesis only from this X link (same account, or this exact post when it links a post)"}
               if rule else {"posts": _queue_posts(s)}),
            "written": bool(rec and rec["fresh"]),
            "written_age_s": rec["age_s"] if rec else None,
            "written_lines": rec["lines"] if rec and rec["fresh"] else None,
        })
    return out





def record_call(db, address: str, handle: str | None, created_at, url: str | None = None, now: datetime | None = None) -> bool:
    """Remember the earliest time this mint was called on X, and who called it. Returns True when a new (or earlier) call is stored."""
    if not address or not MINT_RE.match(address):
        return False
    now = now or datetime.now(timezone.utc)
    ts = _parse_ts(created_at) or now
    ts = min(ts, now)
    iso = ts.strftime("%Y-%m-%dT%H:%M:%SZ")
    handle = (handle or "").lstrip("@")
    handle = handle if HANDLE_RE.match(handle) else None
    ensure_tables(db)
    row = db.execute("SELECT created_at FROM xwatch_calls WHERE address=?", (address,)).fetchone()
    if row:
        prev = _parse_ts(row[0])
        if prev is not None and prev <= ts:
            return False
    db.execute("INSERT INTO xwatch_calls(address,handle,url,created_at,received_at) VALUES(?,?,?,?,?) "
               "ON CONFLICT(address) DO UPDATE SET handle=COALESCE(excluded.handle, xwatch_calls.handle), "
               "url=COALESCE(excluded.url, xwatch_calls.url), created_at=excluded.created_at, received_at=excluded.received_at",
               (address, handle, url, iso, now.timestamp()))
    return True


def calls_for(db, addresses, now: datetime | None = None) -> dict:
    """{address: {handle, url, created_at, age_s, age_h}} for the mints that have a stored first call."""
    now = now or datetime.now(timezone.utc)
    ensure_tables(db)
    out = {}
    addrs = [a for a in (addresses or []) if a]
    if not addrs:
        return out
    q = ",".join("?" * len(addrs))
    for r in db.execute(f"SELECT address,handle,url,created_at FROM xwatch_calls WHERE address IN ({q})", addrs):
        ts = _parse_ts(r[3])
        age = (now - ts).total_seconds() if ts else None
        out[r[0]] = {"handle": r[1], "url": r[2], "created_at": r[3],
                     "age_s": round(age) if age is not None else None,
                     "age_h": (age / 3600.0) if age is not None else None}
    return out


def prepare_row(row: dict) -> dict:
    """Score and mark a lookup/fast row so it can be upserted onto a scan."""
    from . import mcap
    from .scoring import score_pool
    mcap.mark([row])
    row["sig"] = score_pool(row)
    row["ca"] = row["token"]
    return row


def add_rows_now(store, rows: list[dict], now: datetime | None = None) -> int:
    """Put looked-up coins on the latest scan immediately and announce any that qualify as a call."""
    if not rows:
        return 0
    now = now or datetime.now(timezone.utc)
    sid = store.ensure_scan(now, mode="fast")
    for r in rows:
        prepare_row(r)
        store.upsert_signal(sid, r)
    try:
        from . import callsbot
        callsbot.announce_rows(store, rows, source="x_search")
    except Exception:
        pass
    return len(rows)


def discover_now(client, store, cap: int = 15, now: datetime | None = None, log=print, env=None) -> dict:
    """Look up pending X-search candidates right away (max `cap`), upsert hits, announce. Same range rules as a full scan."""
    from . import filter as filt
    from . import mcap
    from . import guard as _guard
    env = env if env is not None else os.environ
    now = now or datetime.now(timezone.utc)
    if _guard.exhausted(store.db, env):
        return {"skipped": "budget", "added": 0, "looked": 0}
    # reuse discover() against an empty row list, then write survivors onto the latest scan
    rows: list[dict] = []
    existing = set()
    sid = store.latest_scan_id()
    if sid:
        existing = store.scan_tokens(sid)
        # seed 'known' so discover tags rather than re-adding coins already on the list
        rows = [{"token": t, "sources": []} for t in existing]
    before = getattr(client, "calls", 0)
    out = discover(client, store, rows, now=now, log=log, env={**dict(env), "XWATCH_CAND_MAX": str(cap)})
    # rows now contains known + newly added; persist the new ones
    fresh = [r for r in rows if r.get("token") not in existing and r.get("pool")]
    n = add_rows_now(store, fresh, now) if fresh else 0
    out["calls"] = getattr(client, "calls", 0) - before
    out["upserted"] = n
    return out


def kick_discover(db_path: str, cap: int = 15, log=print) -> None:
    """Background lookup after an ingest. No-ops when instant checks are disabled or the daily budget is gone."""
    if (os.environ.get("XWATCH_INSTANT") or "1").strip().lower() in ("0", "false", "no", "off"):
        return
    def run():
        try:
            from .client import CoinGeckoOnchain
            from .store import Store
            from . import guard as _guard
            store = Store(db_path)
            try:
                client = CoinGeckoOnchain()
                out = discover_now(client, store, cap=cap, log=log)
                if out.get("calls"):
                    _guard.add(store.db, out["calls"])
                try:
                    from dashboard import _OV_CACHE
                    _OV_CACHE.clear()
                except Exception:
                    pass
                if out.get("upserted") or out.get("added"):
                    log(f"[xwatch] instant: looked {out.get('looked', 0)}, added {out.get('added', 0)}, upserted {out.get('upserted', 0)}")
            finally:
                store.db.close()
        except Exception as e:
            log(f"[xwatch] instant error {type(e).__name__}")
    threading.Thread(target=run, daemon=True, name="xwatch-instant").start()


# ---- X search as a discovery source ---------------------------------------------------------------------------------------
def _mark_cand(db, addr: str, status: str, now: datetime, note: str | None = None) -> None:
    db.execute("UPDATE xwatch_candidates SET status=?, processed_at=?, note=? WHERE address=?", (status, now.timestamp(), note, addr))


def lookup_row(client, addr: str, now: datetime) -> dict | None:
    """One CoinGecko onchain call: the pools that trade this token. -> a scan row (source 'x_search') for the deepest pool, or None."""
    from .collect import normalise
    resp = client.token_pools(addr)
    if not resp or not isinstance(resp, dict):
        return None
    tokens = {i["id"]: i["attributes"] for i in resp.get("included", []) if i.get("type") == "token" and isinstance(i.get("attributes"), dict)}
    best = None
    for pool in resp.get("data") or []:
        try:
            base = ((pool.get("relationships") or {}).get("base_token") or {}).get("data", {}).get("id", "")
            if base != f"solana_{addr}":
                continue
            r = normalise(pool, tokens, "x_search", now)
        except Exception:
            continue
        if r and r.get("token") == addr and (best is None or r["liq"] > best["liq"]):
            best = r
    return best


def discover(client, store, rows: list[dict], now: datetime | None = None, log=print, env=None) -> dict:
    """Second discovery source: contract addresses found on X. Looks up the queued candidates (max XWATCH_CAND_MAX per scan, negative results cached 6h),
    applies the cap range, and appends the survivors to `rows` as normal coins with sources ['x_search']. Junk rules, safety, confirm and the thesis
    run afterwards exactly as for every other coin. Coins added earlier (last 48h) are refreshed each scan so they keep updating."""
    from . import mcap
    from . import filter as filt
    env = env if env is not None else os.environ
    now = now or datetime.now(timezone.utc)
    db = store.db
    ensure_tables(db)
    cap = int(env.get("XWATCH_CAND_MAX", 15) or 15)
    by_tok = {r["token"]: r for r in rows}
    out = {"looked": 0, "added": 0, "known": 0, "out_of_range": 0, "not_found": 0}
    pending = [r[0] for r in db.execute("SELECT address FROM xwatch_candidates WHERE status='new' ORDER BY received_at LIMIT 200")]
    again = [r[0] for r in db.execute("SELECT address FROM xwatch_candidates WHERE status='added' AND received_at > ? ORDER BY received_at DESC LIMIT 30", (now.timestamp() - KEEP_H * 3600,))]
    for addr in pending + again:
        was_new = addr in pending
        if addr in by_tok:                                              # already tracked by the pool sources: just tag it
            srcs = by_tok[addr].setdefault("sources", [])
            if "x_search" not in srcs:
                srcs.append("x_search")
            if was_new:
                _mark_cand(db, addr, "added", now, "already tracked")
                out["known"] += 1
            continue
        neg = store.src_get(f"xcand:neg:{addr}", NEG_TTL)
        if neg is not None:
            st = neg.get("status") or "not_found"
            _mark_cand(db, addr, st, now, "cached")
            out[st] = out.get(st, 0) + (1 if was_new else 0)
            continue
        if out["looked"] >= cap:
            continue
        out["looked"] += 1
        try:
            r = lookup_row(client, addr, now)
        except Exception:
            r = None
        if not r:
            store.src_put(f"xcand:neg:{addr}", {"status": "not_found"})
            _mark_cand(db, addr, "not_found", now)
            out["not_found"] += 1
            continue
        mcap.mark([r])
        reason = filt.cap_reason(r)
        if reason:
            store.src_put(f"xcand:neg:{addr}", {"status": "out_of_range", "cap": r.get("cap_usd")})
            _mark_cand(db, addr, "out_of_range", now, reason)
            out["out_of_range"] += 1
            continue
        rows.append(r)
        by_tok[addr] = r
        _mark_cand(db, addr, "added", now)
        out["added"] += 1 if was_new else 0
        out["refreshed"] = out.get("refreshed", 0) + (0 if was_new else 1)
    db.commit()
    try:
        dump_mirror(db, mirror_path(store.path) if getattr(store, "path", None) else None)
    except Exception:
        pass
    if any(out.values()):
        log(f"  X search discovery: {out['looked']} looked up, {out['added']} added, {out['out_of_range']} out of range, {out['not_found']} not found, {out['known']} already tracked")
    return out
