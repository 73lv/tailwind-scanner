"""Per-user Telegram alert subscriptions for the public web app.

One Tailwind Telegram bot (TELEGRAM_BOT_TOKEN, from @BotFather). People open t.me/<bot>?start=<code> (the 'Get alerts' button on the site makes
a one-time code that carries the tiers they picked) or just send /start. Each subscriber stores their own filters in SQLite:
market-cap tiers (Low $2K-$20K / Average $20K-$150K / Higher $150K-$500K), an optional theme filter, a minimum conviction, and paused / active. Every alert Tailwind raises is
sent to the subscribers whose filters match, in the same short plain-English format as the other channels (ticker, conviction, confirmed
badge, tier + market cap, one-line story, key numbers, one risk, the exit level, the full CA in a tap-to-copy <code> block, sources and
Chart / Jupiter / Tailwind-page buttons).

The bot reads updates with long-polling (getUpdates) in a background thread, so no webhook or open port is needed; an optional webhook mode
exists for hosts that prefer it (PUBLIC_URL + TELEGRAM_WEBHOOK=1). Safety: per-chat hourly cap, per-chat/coin dedupe, spacing between sends,
HTTP 429 retry_after handling, blocked users are deactivated. Dry-run until TELEGRAM_LIVE=1. The bot token is never logged or returned by any API."""
from __future__ import annotations
import hashlib, json, os, re, secrets, threading, time, urllib.error, urllib.request
from datetime import datetime, timezone, timedelta
from . import mcap as mc
from . import filter as filt
from .themes import THEME_ORDER

SCHEMA = """
CREATE TABLE IF NOT EXISTS tg_subs(chat_id INTEGER PRIMARY KEY, username TEXT, tiers TEXT DEFAULT 'low', themes TEXT DEFAULT '', min_conv TEXT DEFAULT 'ANY',
  paused INTEGER DEFAULT 0, active INTEGER DEFAULT 1, created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS tg_codes(code TEXT PRIMARY KEY, tiers TEXT, created REAL, used_chat INTEGER);
CREATE TABLE IF NOT EXISTS tg_sent(id INTEGER PRIMARY KEY, chat_id INTEGER, alert_id INTEGER, key TEXT, token TEXT, msg_id TEXT, ts REAL, dry INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_tg_sent ON tg_sent(chat_id, ts);
CREATE TABLE IF NOT EXISTS tg_state(k TEXT PRIMARY KEY, v TEXT);
"""
CODE_TTL_S = 30 * 60
DEDUPE_MIN = 180
CONV_NEED = {"ANY": 0, "MEDIUM": 2, "HIGH": 3}            # Watch+ / Strong only
CONV_WORD = {"ANY": "any (even Weak)", "MEDIUM": "Watch or Strong", "HIGH": "Strong only"}
# Tailwind's current market-cap tiers (same bands as the website: scanner.filter.BAND_DEFAULTS).
TIERS = ("low", "average", "higher")
LEGACY_TIERS = {"mid": "average", "high": "higher"}          # tiers stored before the bands changed
TIER_NAME = {"low": "Low", "average": "Average", "higher": "Higher"}


def _range(b: str) -> str:
    lo, hi = filt.band_limits()[b]
    return f"{mc.compact_money(lo)}–{mc.compact_money(hi)}"


TIER_TEXT = {b: f"{TIER_NAME[b]} {mc.compact_money(filt.BAND_DEFAULTS[b][0])}–{mc.compact_money(filt.BAND_DEFAULTS[b][1])}" for b in TIERS}


def parse_tiers(s, default=("low",)) -> tuple[str, ...]:
    """'low,average' / list -> tuple of current tiers in order. Legacy 'mid' -> 'average', 'high' -> 'higher'. Falls back to the default."""
    items = s.split(",") if isinstance(s, str) else list(s or [])
    want = {LEGACY_TIERS.get(x, x) for x in (str(i).strip().lower() for i in items)}
    out = tuple(t for t in TIERS if t in want)
    return out or tuple(default)


def card_tier(card: dict) -> str | None:
    """The current tier of an alert card: 'low' / 'average' / 'higher'; None when the cap sits in a gap or outside every tier;
    '' when the cap is unknown (tier unknown: not filtered)."""
    if card.get("band") in TIERS:
        return card["band"]
    cap = card.get("cap_usd")
    if cap is None:
        return ""
    return filt.band_of_cap(cap)

SLEEP = 0.04                                              # spacing between sends (tests set 0)
DISCLAIMER = "Not financial advice. Paper trade first. Data by CoinGecko API."


# ------------------------------------------------------------------------------------------------ transport (mocked in tests)
def _post(token: str, method: str, payload: dict, timeout: float = 15.0) -> tuple[int, dict]:
    """POST to the Telegram Bot API. Returns (http_code, json). The URL (which holds the token) is never logged or raised."""
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=json.dumps(payload).encode(),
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


def ensure_schema(db) -> None:
    db.executescript(SCHEMA)


# ------------------------------------------------------------------------------------------------ storage
def _now() -> datetime:
    return datetime.now(timezone.utc)


def get(db, chat_id: int) -> dict | None:
    ensure_schema(db)
    r = db.execute("SELECT chat_id,username,tiers,themes,min_conv,paused,active FROM tg_subs WHERE chat_id=?", (chat_id,)).fetchone()
    return None if not r else {"chat_id": r[0], "username": r[1], "tiers": list(parse_tiers(r[2] or "low")), "themes": [t for t in (r[3] or "").split("|") if t],
                               "min_conv": r[4] or "ANY", "paused": bool(r[5]), "active": bool(r[6])}


def upsert(db, chat_id: int, username: str | None = None, tiers=None, **kw) -> dict:
    ensure_schema(db)
    cur = get(db, chat_id)
    now = _now().isoformat()
    if not cur:
        db.execute("INSERT INTO tg_subs(chat_id,username,tiers,created,updated) VALUES(?,?,?,?,?)", (chat_id, username, ",".join(parse_tiers(tiers or "low")), now, now))
    else:
        db.execute("UPDATE tg_subs SET active=1, updated=?, username=COALESCE(?,username) WHERE chat_id=?", (now, username, chat_id))
        if tiers:
            db.execute("UPDATE tg_subs SET tiers=? WHERE chat_id=?", (",".join(parse_tiers(tiers)), chat_id))
    for k, v in kw.items():
        col = {"themes": "themes", "min_conv": "min_conv", "paused": "paused"}[k]
        db.execute(f"UPDATE tg_subs SET {col}=? WHERE chat_id=?", ("|".join(v) if k == "themes" else int(v) if k == "paused" else v, chat_id))
    db.commit()
    return get(db, chat_id)


def remove(db, chat_id: int) -> None:
    ensure_schema(db)
    db.execute("DELETE FROM tg_subs WHERE chat_id=?", (chat_id,))
    db.commit()


def wanted_tiers(db) -> set[str]:
    """Tiers at least one active, un-paused subscriber wants (drives which coins can raise alerts at all)."""
    ensure_schema(db)
    out: set[str] = set()
    for (t,) in db.execute("SELECT tiers FROM tg_subs WHERE active=1 AND paused=0"):
        out |= set(parse_tiers(t))
    return out


def count(db) -> int:
    ensure_schema(db)
    return db.execute("SELECT COUNT(*) FROM tg_subs WHERE active=1").fetchone()[0]


def new_code(db, tiers=("low",)) -> str:
    ensure_schema(db)
    code = secrets.token_urlsafe(9)
    db.execute("DELETE FROM tg_codes WHERE created<?", (time.time() - 24 * 3600,))
    db.execute("INSERT INTO tg_codes(code,tiers,created) VALUES(?,?,?)", (code, ",".join(parse_tiers(tiers)), time.time()))
    db.commit()
    return code


def use_code(db, code: str, chat_id: int) -> list[str] | None:
    """One-time: returns the tiers stored with the code, or None when unknown / used / expired."""
    ensure_schema(db)
    r = db.execute("SELECT tiers,created,used_chat FROM tg_codes WHERE code=?", (code,)).fetchone()
    if not r or r[2] is not None or time.time() - r[1] > CODE_TTL_S:
        return None
    db.execute("UPDATE tg_codes SET used_chat=? WHERE code=?", (chat_id, code))
    db.commit()
    return list(parse_tiers(r[0]))


def bot_username(db, token: str) -> str | None:
    u = (os.environ.get("TELEGRAM_BOT_USERNAME") or "").strip().lstrip("@")
    if u:
        return u
    ensure_schema(db)
    r = db.execute("SELECT v FROM tg_state WHERE k='username'").fetchone()
    if r:
        return r[0]
    code, d = HTTP(token, "getMe", {})
    name = ((d or {}).get("result") or {}).get("username") if code == 200 else None
    if name:
        db.execute("INSERT OR REPLACE INTO tg_state(k,v) VALUES('username',?)", (name,))
        db.commit()
    return name


def link_url(db, token: str, tiers=("low",)) -> str | None:
    u = bot_username(db, token)
    return f"https://t.me/{u}?start={new_code(db, tiers)}" if u else None


# ------------------------------------------------------------------------------------------------ bot commands
def _kb(rows):
    return {"inline_keyboard": rows}


def status_text(s: dict) -> str:
    th = ", ".join(s["themes"]) if s["themes"] else "all themes"
    return (f"<b>Your Tailwind alerts</b>\n{'⏸ Paused' if s['paused'] else '▶️ Active'}\n"
            f"Tiers: {', '.join(TIER_TEXT.get(t, t) for t in s['tiers'])}\nThemes: {th}\nConviction: {CONV_WORD[s['min_conv']]}\n\n"
            f"/tiers · /themes · /minconviction · /pause · /resume · /stop")


def tiers_view(s: dict):
    rows = [[{"text": ("✅ " if t in s["tiers"] else "▫️ ") + TIER_TEXT[t], "callback_data": f"t:{t}"}] for t in TIERS]
    bands = ", ".join(f"{TIER_NAME[b]} {_range(b)}" for b in TIERS)
    lim = filt.band_limits()
    gap = any(lim[TIERS[i]][1] < lim[TIERS[i + 1]][0] for i in range(len(TIERS) - 1))
    return (f"Which market-cap tiers do you want alerts for? Tap to switch on or off (at least one stays on). "
            f"Tailwind only alerts on {bands}; coins under {mc.compact_money(lim['low'][0])}{' or between the tiers' if gap else ''} are never alerted."), _kb(rows)


def themes_view(s: dict):
    rows = [[{"text": ("✅ " if not s["themes"] else "▫️ ") + "All themes", "callback_data": "h:all"}]]
    rows += [[{"text": ("✅ " if t in s["themes"] else "▫️ ") + t, "callback_data": f"h:{i}"}] for i, t in enumerate(THEME_ORDER)]
    return "Only alert me about these themes (tap to switch; none selected = all themes):", _kb(rows)


def conv_view(s: dict):
    rows = [[{"text": ("✅ " if s["min_conv"] == k else "▫️ ") + lab, "callback_data": f"c:{k}"}] for k, lab in (("HIGH", "Strong only"), ("MEDIUM", "Watch or Strong"), ("ANY", "Any (even Weak)"))]
    return "Minimum conviction for coin alerts:", _kb(rows)


class Bot:
    """Handles Telegram updates for one database. `send(chat, text, markup)` goes through HTTP (mockable)."""

    def __init__(self, token: str, db, public_url: str = ""):
        self.token, self.db, self.public_url = token, db, public_url

    def call(self, method, payload):
        return HTTP(self.token, method, payload)

    def say(self, chat_id, text, markup=None):
        body = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        if markup:
            body["reply_markup"] = markup
        return self.call("sendMessage", body)

    def handle(self, u: dict) -> None:
        if "callback_query" in u:
            return self._callback(u["callback_query"])
        m = u.get("message") or {}
        chat = (m.get("chat") or {})
        if chat.get("type") != "private" or "id" not in chat:
            return
        cid, text = chat["id"], (m.get("text") or "").strip()
        uname = (m.get("from") or {}).get("username")
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd == "/start":
            tiers = use_code(self.db, arg.strip(), cid) if arg.strip() else None
            s = upsert(self.db, cid, uname, tiers or (get(self.db, cid) or {}).get("tiers") or ["low"])
            self.say(cid, "👋 <b>Welcome to Tailwind</b>\nI send a short alert when a Solana coin starts a narrative: ticker, conviction, market cap, the story, one risk, the exit level and the address.\n\n"
                          + status_text(s) + ("\n\n<i>Your tiers were set from the website.</i>" if tiers else "") + f"\n\n<i>{DISCLAIMER}</i>")
        elif cmd in ("/tiers", "/themes", "/minconviction"):
            s = get(self.db, cid) or upsert(self.db, cid, uname)
            t, kb = {"/tiers": tiers_view, "/themes": themes_view, "/minconviction": conv_view}[cmd](s)
            self.say(cid, t, kb)
        elif cmd == "/pause" and get(self.db, cid):
            self.say(cid, "⏸ Paused. /resume to turn alerts back on.\n\n" + status_text(upsert(self.db, cid, paused=True)))
        elif cmd == "/resume" and get(self.db, cid):
            self.say(cid, "▶️ Alerts are back on.\n\n" + status_text(upsert(self.db, cid, paused=False)))
        elif cmd == "/stop":
            remove(self.db, cid)
            self.say(cid, "You are unsubscribed and your settings are deleted. Send /start to join again.")
        elif cmd == "/status":
            s = get(self.db, cid)
            self.say(cid, status_text(s) if s else "You are not subscribed yet. Send /start.")
        else:
            self.say(cid, "Commands: /start · /tiers · /themes · /minconviction · /pause · /resume · /stop · /status")

    def _callback(self, cb: dict) -> None:
        cid = ((cb.get("message") or {}).get("chat") or {}).get("id")
        mid = (cb.get("message") or {}).get("message_id")
        data = cb.get("data") or ""
        s = get(self.db, cid) if cid else None
        if not s:
            return
        kind, _, v = data.partition(":")
        v = LEGACY_TIERS.get(v, v) if kind == "t" else v               # buttons on messages sent before the tiers changed
        if kind == "t" and v in TIERS:
            tiers = [t for t in TIERS if (t in s["tiers"]) != (t == v)] or s["tiers"]       # toggle; never empty
            s = upsert(self.db, cid, tiers=tiers); view = tiers_view
        elif kind == "h":
            th = [] if v == "all" else [t for t in THEME_ORDER if (t in s["themes"]) != (v.isdigit() and int(v) < len(THEME_ORDER) and THEME_ORDER[int(v)] == t)]
            s = upsert(self.db, cid, themes=th); view = themes_view
        elif kind == "c" and v in CONV_NEED:
            s = upsert(self.db, cid, min_conv=v); view = conv_view
        else:
            return
        self.call("answerCallbackQuery", {"callback_query_id": cb.get("id")})
        t, kb = view(s)
        self.call("editMessageText", {"chat_id": cid, "message_id": mid, "text": t, "reply_markup": kb})

    def poll_once(self, timeout: int = 25, dispatch=None, allowed=None) -> int:
        ensure_schema(self.db)
        r = self.db.execute("SELECT v FROM tg_state WHERE k='offset'").fetchone()
        off = int(r[0]) if r else 0
        code, d = HTTP(self.token, "getUpdates", {"offset": off, "timeout": timeout, "allowed_updates": allowed or ["message", "callback_query"]}, timeout + 10)
        if code != 200:
            return -code
        n = 0
        for u in d.get("result") or []:
            off = max(off, u["update_id"] + 1)
            try:
                (dispatch or (lambda x: self.handle(x)))(u)
            except Exception:
                pass                                                  # one bad update never stops the bot
            n += 1
        self.db.execute("INSERT OR REPLACE INTO tg_state(k,v) VALUES('offset',?)", (str(off),))
        self.db.commit()
        return n


def webhook_secret(token: str) -> str:
    return hashlib.sha256(("tailwind-webhook:" + token).encode()).hexdigest()[:32]


def set_webhook(db, token: str, public_url: str) -> bool:
    code, d = HTTP(token, "setWebhook", {"url": f"{public_url.rstrip('/')}/tg/webhook/{webhook_secret(token)}", "allowed_updates": ["message", "callback_query"]})
    return code == 200


def run_poller(db_path: str, token: str, stop: threading.Event, log=print, router=None, allowed=None) -> None:
    """Long-poll loop for a background thread. Opens its own SQLite connection. router(db, update) replaces the DM-only handler when the
    calls bot shares this token (scanner/tgingress), so the one poller serves DMs and groups."""
    from .store import Store
    db = Store(db_path).db
    bot = Bot(token, db)
    HTTP(token, "deleteWebhook", {})                                  # polling and webhooks are exclusive
    log("[telegram] subscriber bot polling started")
    fails = 0
    while not stop.is_set():
        try:
            n = bot.poll_once(dispatch=(lambda u: router(db, u)) if router else None, allowed=allowed)
        except Exception as e:
            n = -1
            log(f"[telegram] poll error {type(e).__name__}")
        if n < 0:
            fails += 1
            stop.wait(min(60, 2 ** min(fails, 6)))
        else:
            fails = 0


def token_if_enabled() -> str:
    """The bot token, but only when the subscription bot is meant to run in this process: on a public deployment (TAILWIND_PUBLIC=1) or when
    TELEGRAM_SUBSCRIPTIONS=1 is set on purpose. A token that merely sits in a developer's environment (for example one used by another tool) is
    never polled, so a local run cannot steal updates from, or answer on behalf of, someone else's bot."""
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    flag = os.environ.get("TELEGRAM_SUBSCRIPTIONS", "").strip().lower()
    if not tok or flag in ("0", "false", "no", "off"):
        return ""
    public = os.environ.get("TAILWIND_PUBLIC", "").strip().lower() in ("1", "true", "yes", "on")
    return tok if public or flag in ("1", "true", "yes", "on") else ""


def start_background(db_path: str, token: str, log=print, router=None, allowed=None) -> threading.Event:
    stop = threading.Event()
    threading.Thread(target=run_poller, args=(db_path, token, stop, log, router, allowed), daemon=True, name="tg-bot").start()
    return stop


# ------------------------------------------------------------------------------------------------ broadcast
def _matches(sub: dict, card: dict, trigger: str, rank: dict) -> bool:
    if trigger == "theme_rising":
        return not sub["themes"] or card.get("name") in sub["themes"]
    t = card_tier(card)
    if t is None or (t and t not in sub["tiers"]):                   # None: outside every current tier
        return False
    if sub["themes"] and card.get("theme") not in sub["themes"]:
        return False
    if trigger.startswith("followup"):
        return True                                                   # follow-ups go to whoever got the original (checked by caller)
    return rank.get(card.get("conviction"), 0) >= CONV_NEED[sub["min_conv"]]


def broadcast(db, card: dict, trigger: str, extra: dict | None, cfg, alert_id: int | None = None, reply_alert: int | None = None,
              live: bool = False, now: datetime | None = None) -> dict:
    """Send one alert to every subscriber whose filters match. Dry-run (live=False) renders and counts but sends nothing."""
    from . import alerts
    ensure_schema(db)
    now = now or _now()
    ts = now.timestamp()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "") if not hasattr(cfg, "secret") else (cfg.secret("tg_token") or os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    msg = alerts.theme_message(card, cfg) if trigger == "theme_rising" else alerts.telegram_message(card, trigger, extra)
    btns = [[b for b in row if b["url"].startswith("https://")] for row in msg["buttons"]]
    markup = {"inline_keyboard": [r for r in btns if r]} if any(btns) else None
    key = f"{card.get('ca') or card.get('name')}:{trigger}"
    tok = card.get("ca")
    max_h = int(os.environ.get("TELEGRAM_MAX_PER_CHAT_HOUR") or 20)
    subs = [get(db, r[0]) for r in db.execute("SELECT chat_id FROM tg_subs WHERE active=1 AND paused=0").fetchall()]
    sent = matched = limited = failed = 0
    for s in subs:
        if not _matches(s, card, trigger, alerts.CONV_RANK):
            continue
        orig = None
        if trigger.startswith("followup"):
            orig = db.execute("SELECT msg_id FROM tg_sent WHERE chat_id=? AND token=? AND (key LIKE '%:new_cross' OR key LIKE '%:conviction_up') ORDER BY id DESC LIMIT 1",
                              (s["chat_id"], tok)).fetchone()
            if not orig:
                continue
        if db.execute("SELECT 1 FROM tg_sent WHERE chat_id=? AND key=? AND dry=0 AND ts>?", (s["chat_id"], key, ts - DEDUPE_MIN * 60)).fetchone():
            continue                                                  # same coin + trigger recently
        matched += 1
        if db.execute("SELECT COUNT(*) FROM tg_sent WHERE chat_id=? AND ts>? AND dry=0", (s["chat_id"], ts - 3600)).fetchone()[0] >= max_h:
            limited += 1
            continue
        if not live or not token:
            db.execute("INSERT INTO tg_sent(chat_id,alert_id,key,token,msg_id,ts,dry) VALUES(?,?,?,?,?,?,1)", (s["chat_id"], alert_id, key, tok, None, ts))
            continue
        body = {"chat_id": s["chat_id"], "text": msg["text"], "parse_mode": "HTML", "disable_web_page_preview": True}
        if markup:
            body["reply_markup"] = markup
        if orig and orig[0]:
            body["reply_to_message_id"] = int(orig[0]); body["allow_sending_without_reply"] = True
        code, d = HTTP(token, "sendMessage", body)
        if code == 429:                                               # Telegram flood control: wait the asked time (capped), retry once
            time.sleep(min(float(((d or {}).get("parameters") or {}).get("retry_after", 1)), 5.0) if SLEEP else 0)
            code, d = HTTP(token, "sendMessage", body)
            if code == 429:
                limited += 1
                break                                                 # stop this broadcast; the rest will get the next alert
        if code == 403:                                               # the user blocked the bot: stop sending to them
            db.execute("UPDATE tg_subs SET active=0 WHERE chat_id=?", (s["chat_id"],))
            failed += 1
            continue
        if code == 200:
            mid = str(((d or {}).get("result") or {}).get("message_id") or "")
            db.execute("INSERT INTO tg_sent(chat_id,alert_id,key,token,msg_id,ts,dry) VALUES(?,?,?,?,?,?,0)", (s["chat_id"], alert_id, key, tok, mid, ts))
            sent += 1
        else:
            failed += 1
        if SLEEP:
            time.sleep(SLEEP)
    db.commit()
    if not subs or not matched:
        status = "none"
    elif not live or not token:
        status = f"dry_run"
    else:
        status = f"sent:{sent}" if sent else ("failed" if failed else "limited")
    return {"status": status, "subscribers": len(subs), "matched": matched, "sent": sent, "limited": limited, "failed": failed,
            "sample": {"text": msg["text"], "parse_mode": "HTML", "buttons": msg["buttons"]}}
