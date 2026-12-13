"""Public Telegram group-calls bot: posts a call when a new non-junk Low-tier coin is caught early
(Low tier $2K-$20K with liquidity >= $3K, pool under 6 hours old, not already run).

Enabled only when TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME are both set. The webhook
is /api/telegram/webhook/<TELEGRAM_WEBHOOK_SECRET> and is registered with setWebhook
(including secret_token) on startup when PUBLIC_URL is set. The token is never logged,
printed, or returned by any API.

Subscribers are stored in SQLite and mirrored to a JSON file next to the database so a
deploy that resets the DB can still restore the list. If that file is also wiped, groups
re-join with /start or by adding the bot again.
"""
from __future__ import annotations
import hmac, hashlib, json, os, re, threading, time, urllib.error, urllib.request
from datetime import datetime, timezone
from . import filter as filt
from . import mcap as mc
from . import loresrc

TIERS = ("low", "average", "higher")
HELP = (
    "Tailwind posts a call in this chat when a new coin shows up on the scanner "
    "(fast lane, a full scan, or an X call).\n\n"
    "/subscribe — start (or resume) calls in this chat\n"
    "/stop — unsubscribe this chat\n"
    "/tier low | average | higher | all — only those market-cap tiers (default all)\n"
    "/help — this message\n\n"
    "Not financial advice. Do your own research. Data by CoinGecko API."
)
SITE_DEFAULT = "https://tailwind-scanner.onrender.com"
PER_CHAT_S = 1.0          # Telegram: keep about 1 message/s per chat
GLOBAL_S = 1.0 / 30       # and under 30/s overall
_last_global = 0.0
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls_subs(chat_id INTEGER PRIMARY KEY, title TEXT, typ TEXT, tiers TEXT DEFAULT 'all',
  active INTEGER DEFAULT 1, created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS calls_sent(chat_id INTEGER, token TEXT, ts REAL, PRIMARY KEY(chat_id, token));
CREATE INDEX IF NOT EXISTS ix_calls_sent_ts ON calls_sent(ts);
"""


def _env(env, key) -> str:
    return ((env if env is not None else os.environ).get(key) or "").strip()


# Render / typo fallbacks: the canonical name is TELEGRAM_BOT_TOKEN.
TOKEN_KEYS = ("TELEGRAM_BOT_TOKEN", "Telegram_bot_token", "Telegram_bot_father")


def token(env=None) -> str:
    """Bot token from TELEGRAM_BOT_TOKEN, or the typo'd Render names if that is unset. Never log the value."""
    for k in TOKEN_KEYS:
        v = _env(env, k)
        if v:
            return v
    return ""


def username(env=None) -> str:
    return _env(env, "TELEGRAM_BOT_USERNAME").lstrip("@")


def webhook_secret(env=None) -> str:
    return _env(env, "TELEGRAM_WEBHOOK_SECRET")


def site_url(env=None) -> str:
    return (_env(env, "PUBLIC_URL") or SITE_DEFAULT).rstrip("/")


def enabled(env=None) -> bool:
    """On only when both the token and the public username are set (the webhook secret is needed to receive updates)."""
    return bool(token(env) and username(env))


def startgroup_url(env=None) -> str | None:
    u = username(env)
    return f"https://t.me/{u}?startgroup=calls" if u else None


def status(env=None) -> dict:
    """Public status for the Alerts panel. Never includes the token or the webhook secret."""
    on = enabled(env) and bool(webhook_secret(env))
    return {"enabled": on, "username": username(env) or None, "startgroup_url": startgroup_url(env) if on else None}


def check_secret(given: str | None, header: str | None = None, env=None) -> bool:
    """Constant-time check of the path secret and, when present, the X-Telegram-Bot-Api-Secret-Token header."""
    want = webhook_secret(env)
    if not want or not given:
        return False
    ok = hmac.compare_digest(hashlib.sha256(want.encode()).digest(), hashlib.sha256(str(given).strip().encode()).digest())
    if header is not None and str(header).strip():
        ok = ok and hmac.compare_digest(hashlib.sha256(want.encode()).digest(), hashlib.sha256(str(header).strip().encode()).digest())
    return ok


# ------------------------------------------------------------------------------------------------ transport (URL never logged)
def _post(tok: str, method: str, payload: dict, timeout: float = 15.0) -> tuple[int, dict]:
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/{method}", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": type(e).__name__}


HTTP = _post


def ensure(db) -> None:
    db.executescript(SCHEMA)


def mirror_path(db_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(db_path)) or ".", "calls_subs.json")


def _dump_mirror(db, path: str) -> None:
    ensure(db)
    rows = [{"chat_id": r[0], "title": r[1], "typ": r[2], "tiers": r[3] or "all", "active": bool(r[4])}
            for r in db.execute("SELECT chat_id,title,typ,tiers,active FROM calls_subs")]
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"subs": rows}, f)
    os.replace(tmp, path)


def load_mirror(db, path: str) -> int:
    """Restore subscribers from the JSON mirror into an empty (or partial) SQLite table. Returns how many were added."""
    ensure(db)
    if not path or not os.path.isfile(path):
        return 0
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception:
        return 0
    n, now = 0, datetime.now(timezone.utc).isoformat()
    for s in (data.get("subs") if isinstance(data, dict) else data) or []:
        if not isinstance(s, dict):
            continue
        try:
            cid = int(s["chat_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if db.execute("SELECT 1 FROM calls_subs WHERE chat_id=?", (cid,)).fetchone():
            continue
        db.execute("INSERT INTO calls_subs(chat_id,title,typ,tiers,active,created,updated) VALUES(?,?,?,?,?,?,?)",
                   (cid, s.get("title"), s.get("typ") or "group", s.get("tiers") or "all", 1 if s.get("active", True) else 0, now, now))
        n += 1
    if n:
        db.commit()
    return n


def subscribe(db, chat_id: int, title: str | None = None, typ: str = "group", path: str | None = None) -> dict:
    ensure(db)
    now = datetime.now(timezone.utc).isoformat()
    cur = db.execute("SELECT tiers,active FROM calls_subs WHERE chat_id=?", (chat_id,)).fetchone()
    if cur:
        db.execute("UPDATE calls_subs SET active=1, updated=?, title=COALESCE(?,title), typ=COALESCE(?,typ) WHERE chat_id=?",
                   (now, title, typ, chat_id))
        tiers = cur[0] or "all"
    else:
        db.execute("INSERT INTO calls_subs(chat_id,title,typ,tiers,active,created,updated) VALUES(?,?,?,?,1,?,?)",
                   (chat_id, title, typ, "all", now, now))
        tiers = "all"
    db.commit()
    if path:
        _dump_mirror(db, path)
    return {"chat_id": chat_id, "tiers": tiers, "active": True}


def unsubscribe(db, chat_id: int, path: str | None = None) -> None:
    ensure(db)
    db.execute("UPDATE calls_subs SET active=0, updated=? WHERE chat_id=?", (datetime.now(timezone.utc).isoformat(), chat_id))
    db.commit()
    if path:
        _dump_mirror(db, path)


def set_tiers(db, chat_id: int, raw: str, path: str | None = None) -> str | None:
    """Set the chat's tier filter. Returns the stored value, or None if the argument was not understood."""
    w = (raw or "").strip().lower()
    if w in ("all", "*", "any"):
        val = "all"
    elif w in TIERS:
        val = w
    else:
        return None
    ensure(db)
    if not db.execute("SELECT 1 FROM calls_subs WHERE chat_id=?", (chat_id,)).fetchone():
        subscribe(db, chat_id, path=path)
    db.execute("UPDATE calls_subs SET tiers=?, active=1, updated=? WHERE chat_id=?", (val, datetime.now(timezone.utc).isoformat(), chat_id))
    db.commit()
    if path:
        _dump_mirror(db, path)
    return val


def active_subs(db) -> list[dict]:
    ensure(db)
    return [{"chat_id": r[0], "tiers": r[1] or "all", "title": r[2]} for r in
            db.execute("SELECT chat_id,tiers,title FROM calls_subs WHERE active=1")]


def _sent(db, chat_id: int, token_addr: str) -> bool:
    return bool(db.execute("SELECT 1 FROM calls_sent WHERE chat_id=? AND token=?", (chat_id, token_addr)).fetchone())


def _mark(db, chat_id: int, token_addr: str) -> None:
    db.execute("INSERT OR IGNORE INTO calls_sent(chat_id,token,ts) VALUES(?,?,?)", (chat_id, token_addr, time.time()))
    db.commit()


# ------------------------------------------------------------------------------------------------ messages
def _money(x):
    if x is None:
        return "?"
    for d, s in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(x) >= d:
            return f"${x/d:.1f}{s}"
    return f"${x:.0f}"


def _post_of(coin: dict) -> dict:
    """The coin's X post for the lore / X lines: {handle, url, text}. A written thesis's own post wins, then the raw catalyst post."""
    wr = coin.get("written") if isinstance(coin.get("written"), dict) else {}
    xp = coin.get("x_post") if isinstance(coin.get("x_post"), dict) else {}
    handle = wr.get("handle") or xp.get("handle") or coin.get("thesis_handle")
    url = wr.get("post_url") or xp.get("url") or xp.get("post_url") or coin.get("thesis_post_url")
    if wr.get("handle") and not url and str(xp.get("handle") or "").lower() == str(wr["handle"]).lower():
        url = xp.get("url") or xp.get("post_url")
    return {"handle": handle or "", "url": url, "text": xp.get("text")}


def enrich_coin(db, coin: dict) -> dict:
    """Attach the coin's written thesis and X post (from the xwatch tables) so the call can lead with its source. Best effort, never raises."""
    try:
        from . import xwatch
        addr = coin.get("token") or coin.get("ca")
        if not addr:
            return coin
        if not (coin.get("thesis_lines") or ((coin.get("card") or {}).get("lore") or {}).get("thesis_lines")):
            rec = xwatch.written_for(db, addr)
            if rec:
                coin["thesis_lines"] = list(rec["lines"])
                coin["written"] = {"handle": rec.get("handle"), "post_url": rec.get("post_url")}
        if not isinstance(coin.get("x_post"), dict):
            from . import writeup
            rows = db.execute("SELECT handle,text,url FROM xwatch_posts WHERE matched_coin_id=? ORDER BY created_at DESC LIMIT 8", (addr,)).fetchall()
            rows += db.execute("SELECT handle,text,url FROM xwatch_candidates WHERE address=? ORDER BY received_at DESC LIMIT 3", (addr,)).fetchall()
            for h, t, u in rows:
                if h and t and not writeup.is_promo(t):
                    coin["x_post"] = {"handle": h, "text": t, "url": u}
                    break
    except Exception:
        pass
    return coin


def format_call(coin: dict, site: str | None = None) -> str:
    """Plain-text call: ticker, name, tier, mcap, liquidity, 1h change, thesis lines, CA, links."""
    site = (site or site_url()).rstrip("/")
    sym = coin.get("symbol") or "?"
    name = coin.get("name") or sym
    band = coin.get("band") or filt.band_of(coin) or "low"
    label = {"low": "Low", "average": "Average", "higher": "Higher"}.get(band, band)
    cap = coin.get("cap_usd")
    kind = coin.get("cap_kind") or ""
    liq = coin.get("liq")
    chg = coin.get("chg_h1")
    chg_s = f"{chg:+.1f}%" if isinstance(chg, (int, float)) else "?"
    lore = ((coin.get("card") or {}).get("lore") or {})
    lines = list(lore.get("thesis_lines") or coin.get("thesis_lines") or [])
    if not lines:
        th = lore.get("thesis") or coin.get("thesis")
        if isinstance(th, str) and th.strip():
            lines = [th.strip()]
        elif isinstance(th, dict) and th.get("headline"):
            lines = [str(th["headline"])]
    post = _post_of(coin)
    src_lines = loresrc.build(lines, post)           # source-first lore: 'Lore: From an X post by @h: "..."' + 'X: post by @h (url)'
    if src_lines:
        lines = src_lines
    elif lines and not re.match(r"(?i)^\s*thesis:", lines[0]):
        lines = ["thesis: " + lines[0]] + lines[1:]
    ca = coin.get("token") or coin.get("ca") or ""
    pool = coin.get("pool") or ""
    bits = [f"${sym} — {name}", f"Tier: {label} · Mcap {_money(cap)}" + (f" {kind}" if kind else "") + f" · Liq {_money(liq)} · 1h {chg_s}", ""]
    bits.extend(lines or ["thesis: no clear story on x yet, it's just trading on momentum."])
    bits.append("")
    if ca:
        bits.append(f"CA: `{ca}`")
        bits.append(f"Write-up: {site}/#t={ca}")
    if pool:
        bits.append(f"Chart: https://www.geckoterminal.com/solana/pools/{pool}")
    bits.append("")
    bits.append("Not financial advice. Data by CoinGecko API.")
    return "\n".join(bits)


def _pace() -> None:
    global _last_global
    with _lock:
        now = time.time()
        wait = GLOBAL_S - (now - _last_global)
        if wait > 0:
            time.sleep(wait)
        _last_global = time.time()


def _send(tok: str, chat_id: int, text: str) -> int:
    """Send one message. Returns the HTTP status (403 means the bot was removed)."""
    _pace()
    code, _ = HTTP(tok, "sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})
    if code == 429:
        time.sleep(1.5)
        code, _ = HTTP(tok, "sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})
    return code


# Telegram calls: only Low-tier coins the scanner caught early (Adam, 7 Dec 2026: "Only send low caps you find early").
CALLS_BAND = "low"                 # Low tier: market cap $2K-$20K (filter.BAND_DEFAULTS), liquidity >= $3K floor
EARLY_MAX_AGE_H = 6.0              # the dashboard "New" chip: pool under 6 hours old
NOT_EARLY_STAGES = ("EXTENDED", "REVIVAL", "MATURE")   # already ran, or an old pool
NOT_EARLY_FLAGS = ("OVEREXTENDED", "OLD_POOL")


def _pool_age_h(coin: dict):
    """Pool age in hours; None when unknown (collect.py stores 9999 when pool_created_at is missing)."""
    a = filt._num(coin.get("age_h"))
    if a is None or a >= 9999:
        return None
    return a


def is_low_tier(coin: dict) -> bool:
    """Low tier with a known market cap (or FDV) of $2K-$20K and liquidity at or above the $3K Low floor."""
    cap, _ = filt.cap_of(coin)
    if cap is None or filt.band_of_cap(cap) != CALLS_BAND:
        return False
    liq = filt._num(coin.get("liq"))
    return liq is not None and liq >= filt.junk_min_liq(band=CALLS_BAND)


def is_early(coin: dict) -> bool:
    """Caught early: the pool is under 6 hours old (the New chip rule), and it has not already run
    (stage EXTENDED / OVEREXTENDED) and is not an old pool (REVIVAL / MATURE / OLD_POOL). Unknown age is not early."""
    age = _pool_age_h(coin)
    if age is None or age >= EARLY_MAX_AGE_H:
        return False
    sig = coin.get("sig") if isinstance(coin.get("sig"), dict) else {}
    stage = str(sig.get("stage") or coin.get("stage") or "").upper()
    if stage in NOT_EARLY_STAGES:
        return False
    flags = sig.get("flags") or coin.get("flags") or []
    if isinstance(flags, str):
        flags = flags.split(",")
    return not (set(flags) & set(NOT_EARLY_FLAGS))


DEFAULT_MIN_SCORE = 30


def min_score(env=None) -> float:
    """Minimum scanner score (0-100) a coin needs to be announced; env CALLS_MIN_SCORE, default 30."""
    env = os.environ if env is None else env
    try:
        return float(env.get("CALLS_MIN_SCORE", DEFAULT_MIN_SCORE))
    except (TypeError, ValueError):
        return float(DEFAULT_MIN_SCORE)


def score_of(coin: dict) -> float:
    """The scanner score of a coin row (sig.score on a scan row, score on a dashboard row). Unknown score counts as 0, so it is not announced."""
    sig = coin.get("sig") if isinstance(coin.get("sig"), dict) else {}
    n = filt._num(sig.get("score"))
    if n is None:
        n = filt._num(coin.get("score"))
    return n if n is not None else 0.0


def is_callable(coin: dict) -> bool:
    """A coin that should be announced: Low tier ($2K-$20K cap, liquidity >= $3K), caught early (pool < 6h old, not
    already run), scanner score >= CALLS_MIN_SCORE (30), and not junk (no-story alone is allowed for a fast or X-search find)."""
    if not is_low_tier(coin) or not is_early(coin):
        return False
    if score_of(coin) < min_score():                   # a coin below the minimum scanner score is never announced
        return False
    reasons = [r for r in (filt.classify(coin).get("junk_reasons") or []) if r != filt.REASON_NO_STORY]
    return not reasons


def announce_rows(store, rows: list[dict], source: str = "", path: str | None = None, env=None) -> dict:
    """Send one message per subscribed chat for each new non-junk coin not already sent to that chat. Never re-sends."""
    env = env if env is not None else os.environ
    tok, out = token(env), {"sent": 0, "skipped": 0, "chats": 0, "dropped": 0}
    if not tok or not enabled(env) or not rows:
        return out
    db = store.db
    ensure(db)
    subs = active_subs(db)
    out["chats"] = len(subs)
    path = path or (mirror_path(getattr(store, "path", "") or "") if getattr(store, "path", None) else None)
    for coin in rows:
        if not is_callable(coin):
            out["skipped"] += 1
            continue
        addr = coin.get("token") or coin.get("ca")
        if not addr:
            continue
        band = coin.get("band") or filt.band_of(coin) or "low"
        text = format_call(enrich_coin(db, coin))
        for s in subs:
            want = s["tiers"] or "all"
            if want != "all" and want != band:
                continue
            if _sent(db, s["chat_id"], addr):
                out["skipped"] += 1
                continue
            code = _send(tok, s["chat_id"], text)
            if code == 403:
                unsubscribe(db, s["chat_id"], path=path)
                out["dropped"] += 1
                continue
            if 200 <= code < 300:
                _mark(db, s["chat_id"], addr)
                out["sent"] += 1
            else:
                out["skipped"] += 1
            time.sleep(PER_CHAT_S)
    return out


# ------------------------------------------------------------------------------------------------ webhook updates
def _chat_meta(chat: dict) -> tuple[int | None, str, str]:
    if not isinstance(chat, dict) or chat.get("id") is None:
        return None, "", "group"
    typ = chat.get("type") or "group"
    title = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x) or None
    try:
        return int(chat["id"]), title or typ, typ
    except (TypeError, ValueError):
        return None, "", typ


def handle_update(db, update: dict, path: str | None = None) -> dict:
    """Process one Telegram update. Safe to call with any payload; returns a small {ok, action} dict."""
    ensure(db)
    if not isinstance(update, dict):
        return {"ok": False, "action": "ignored"}
    # bot added to / removed from a chat
    mm = update.get("my_chat_member")
    if isinstance(mm, dict):
        cid, title, typ = _chat_meta(mm.get("chat") or {})
        new = ((mm.get("new_chat_member") or {}).get("status") or "")
        if cid is None:
            return {"ok": True, "action": "ignored"}
        if new in ("member", "administrator"):
            subscribe(db, cid, title=title, typ=typ, path=path)
            _send(token(), cid, "Tailwind calls are on for this chat.\n\n" + HELP)
            return {"ok": True, "action": "subscribed"}
        if new in ("left", "kicked"):
            unsubscribe(db, cid, path=path)
            return {"ok": True, "action": "removed"}
        return {"ok": True, "action": "ignored"}
    msg = update.get("message") or update.get("channel_post") or {}
    if not isinstance(msg, dict):
        return {"ok": True, "action": "ignored"}
    cid, title, typ = _chat_meta(msg.get("chat") or {})
    text = (msg.get("text") or "").strip()
    if cid is None or not text.startswith("/"):
        return {"ok": True, "action": "ignored"}
    cmd, _, rest = text.partition(" ")
    cmd = cmd.split("@", 1)[0].lower()
    if cmd in ("/start", "/subscribe"):
        subscribe(db, cid, title=title, typ=typ, path=path)
        _send(token(), cid, "Tailwind calls are on for this chat.\n\n" + HELP)
        return {"ok": True, "action": "subscribed"}
    if cmd == "/stop":
        unsubscribe(db, cid, path=path)
        _send(token(), cid, "Calls are off for this chat. Send /subscribe or add the bot again to turn them back on.")
        return {"ok": True, "action": "stopped"}
    if cmd == "/tier" or cmd == "/tiers":
        val = set_tiers(db, cid, rest, path=path)
        if val is None:
            _send(token(), cid, "Use /tier low, /tier average, /tier higher, or /tier all.")
            return {"ok": True, "action": "bad_tier"}
        label = "every tier" if val == "all" else f"the {val} tier"
        _send(token(), cid, f"This chat will get calls from {label}.")
        return {"ok": True, "action": "tier", "tiers": val}
    if cmd == "/help":
        _send(token(), cid, HELP)
        return {"ok": True, "action": "help"}
    return {"ok": True, "action": "ignored"}


def set_webhook(public_url: str, env=None) -> bool:
    """Register /api/telegram/webhook/<secret> with Telegram, including secret_token. Returns True on ok. Never logs the URL."""
    env = env if env is not None else os.environ
    tok, secret = token(env), webhook_secret(env)
    base = (public_url or site_url(env)).rstrip("/")
    if not tok or not secret or not base.startswith("https://"):
        return False
    code, d = HTTP(tok, "setWebhook", {
        "url": f"{base}/api/telegram/webhook/{secret}",
        "secret_token": secret,
        "allowed_updates": ["message", "my_chat_member", "callback_query", "channel_post"],     # callback_query: the DM bot shares this webhook (see tgingress)
        "drop_pending_updates": False,
    })
    return 200 <= code < 300 and bool((d or {}).get("ok"))
