"""Pump.fun discovery (DISCOVERY_PUMP=1): finds coins the way the alpha-calls bot does, from free keyless pump.fun sources, and feeds them into
the normal scan as extra rows (source 'pump'). Additive: CoinGecko pool discovery and the X candidate feed are unchanged.

Sources (stdlib only, light, reconnecting):
  - PumpPortal public websocket wss://pumpportal.fun/api/data: subscribeNewToken (every launch, with its metadata uri) + subscribeMigration
    (graduations off the bonding curve).
  - pump.fun frontend-api-v3 /coins/currently-live (polled every PUMP_POLL_S, default 60 s): coins being traded now, with usd_market_cap and
    the coin's own X link (the 'twitter' field).
  - The coin's pump.fun metadata JSON (its 'uri', usually IPFS) for the X link of coins the live list does not carry.
  - Optional HELIUS_API_KEY (DAS getAsset) to find the metadata uri of a coin we never saw launch. Without it that lookup is skipped.
Each scan looks up at most PUMP_DISC_MAX (default 8) of the freshest discovered coins on CoinGecko onchain (one call each, negative results
cached), applies the existing cap range, and appends survivors; the existing tiers, junk filters (incl. the Low-tier post-mortem gates), safety,
scoring and thesis steps then run exactly as for every other coin.

The pump.fun X link is also the ONLY accepted thesis source (see xwatch.thesis_queue / clean_thesis).
"""
from __future__ import annotations
import base64, json, os, re, socket, ssl, sqlite3, struct, threading, time, urllib.request
from datetime import datetime, timezone

PP_HOST, PP_PATH = "pumpportal.fun", "/api/data"
LIVE_URL = "https://frontend-api-v3.pump.fun/coins/currently-live?limit=100&offset=0&includeNsfw=false"
UA = {"User-Agent": "tailwind-scanner/1.0 (+read-only, cached)", "Accept": "application/json"}
MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
X_LINK = re.compile(r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})(?:/status(?:es)?/(\d+))?/?(?:[?#].*)?$", re.I)
NOT_HANDLES = {"i", "home", "search", "intent", "share", "hashtag", "explore", "communities"}
MAX_MEM = 3000
STATE = {"enabled": False, "ws_connected": False, "ws_msgs": 0, "ws_creates": 0, "ws_migrations": 0, "ws_errors": 0, "ws_last_error": None,
         "live_polls": 0, "live_errors": 0, "live_coins": 0, "seen": 0, "scans": 0, "looked": 0, "added": 0, "added_by_band": {},
         "found_by_band": {}, "out_of_range": 0, "not_found": 0, "known": 0}
_LOCK = threading.Lock()
_STOP = threading.Event()

SCHEMA = """CREATE TABLE IF NOT EXISTS pump_coins(mint TEXT PRIMARY KEY, symbol TEXT, name TEXT, twitter TEXT, uri TEXT, mc_usd REAL,
  complete INTEGER DEFAULT 0, source TEXT, first_seen REAL, last_seen REAL, meta_tried REAL, status TEXT, status_at REAL)"""


def enabled(env=None) -> bool:
    return ((env if env is not None else os.environ).get("DISCOVERY_PUMP") or "").strip().lower() in ("1", "true", "yes", "on")


def thesis_rule_on(env=None) -> bool:
    """THESIS_PUMP_X_ONLY (default on): theses come only from the coin's pump.fun X link. '0' restores the old any-source behaviour (tests)."""
    return ((env if env is not None else os.environ).get("THESIS_PUMP_X_ONLY") or "1").strip().lower() not in ("0", "false", "no", "off")


def ensure(db):
    db.execute(SCHEMA)


def parse_x_link(url) -> dict | None:
    """'https://x.com/foo' -> {handle:'foo', status:None}; 'https://x.com/foo/status/123' -> {handle:'foo', status:'123'}; x.com/i/status/1 -> handle None."""
    if not isinstance(url, str):
        return None
    m = X_LINK.match(url.strip())
    if not m:
        return None
    h = m.group(1)
    h = None if h.lower() in NOT_HANDLES else h
    if not h and not m.group(2):
        return None
    return {"handle": h, "status": m.group(2), "url": url.strip()}


def _clean_x(url):
    return url.strip()[:300] if parse_x_link(url) else None


# ---------- storage ----------
def upsert(db, mint, now=None, **kw):
    if not MINT_RE.match(mint or ""):
        return
    ensure(db)
    now = now or time.time()
    row = db.execute("SELECT 1 FROM pump_coins WHERE mint=?", (mint,)).fetchone()
    kw = {k: v for k, v in kw.items() if v is not None}
    if "twitter" in kw:
        kw["twitter"] = _clean_x(kw["twitter"])
        if not kw["twitter"]:
            kw.pop("twitter")
    if row:
        if kw:
            db.execute(f"UPDATE pump_coins SET {', '.join(k + '=?' for k in kw)}, last_seen=? WHERE mint=?", [*kw.values(), now, mint])
        else:
            db.execute("UPDATE pump_coins SET last_seen=? WHERE mint=?", (now, mint))
    else:
        cols = ["mint", "first_seen", "last_seen", *kw]
        db.execute(f"INSERT INTO pump_coins({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [mint, now, now, *kw.values()])


def _get_json(url, timeout=10, data=None):
    req = urllib.request.Request(url, headers={**UA, **({"Content-Type": "application/json"} if data else {})}, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(400_000) or b"null")


def _ipfs(uri: str) -> str:
    m = re.match(r"^ipfs://(.+)$", uri or "")
    return f"https://ipfs.io/ipfs/{m.group(1)}" if m else uri


def fetch_meta_twitter(uri: str) -> str | None:
    if not isinstance(uri, str) or not re.match(r"^(https://|ipfs://)", uri):
        return None
    try:
        md = _get_json(_ipfs(uri), timeout=8)
    except Exception:
        return None
    if not isinstance(md, dict):
        return None
    tw = md.get("twitter") or ((md.get("extensions") or {}).get("twitter") if isinstance(md.get("extensions"), dict) else None)
    return _clean_x(tw) if isinstance(tw, str) else None


def das_uri(mint: str, env=None) -> str | None:
    key = ((env if env is not None else os.environ).get("HELIUS_API_KEY") or "").strip()
    if not key:
        return None
    try:
        d = _get_json("https://mainnet.helius-rpc.com/?api-key=" + key, timeout=8,
                      data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getAsset", "params": {"id": mint}}).encode())
        return (((d or {}).get("result") or {}).get("content") or {}).get("json_uri")
    except Exception:
        return None


def x_link(db, mint: str, fetch: bool = True, now=None, env=None) -> str | None:
    """The coin's own X link from pump.fun (its 'twitter' field / metadata). Cached in pump_coins; a failed lookup is retried after 6 h."""
    if not MINT_RE.match(mint or ""):
        return None
    ensure(db)
    now = now or time.time()
    r = db.execute("SELECT twitter, uri, meta_tried FROM pump_coins WHERE mint=?", (mint,)).fetchone()
    if r and r[0]:
        return r[0]
    if not fetch or (r and r[2] and now - r[2] < 6 * 3600):
        return None
    uri = (r[1] if r else None) or das_uri(mint, env)
    tw = fetch_meta_twitter(uri) if uri else None
    upsert(db, mint, now, uri=uri, twitter=tw, meta_tried=now)
    db.commit()
    return tw


def x_links(db, mints, fetch_budget: int = 10, env=None) -> dict:
    out, budget = {}, fetch_budget
    for m in mints:
        tw = x_link(db, m, fetch=budget > 0, env=env)
        if tw is None and budget > 0:
            r = db.execute("SELECT meta_tried FROM pump_coins WHERE mint=?", (m,)).fetchone()
            if r and r[0] and time.time() - r[0] < 5:
                budget -= 1
        out[m] = tw
    return out


def thesis_matches(link: str | None, handle: str | None, post_url: str | None) -> bool:
    """A thesis is accepted only from the coin's pump.fun X link: a profile link needs the same handle (from the thesis handle or its post URL);
    a post link needs the same status id, or the same author handle when the link names one."""
    ln = parse_x_link(link)
    if not ln:
        return False
    pu = parse_x_link(post_url) if post_url else None
    hs = {h.lower() for h in [(handle or "").lstrip("@") or None, pu and pu["handle"]] if h}
    if ln["status"] and pu and pu["status"] == ln["status"]:
        return True
    return bool(ln["handle"] and ln["handle"].lower() in hs)


# ---------- minimal stdlib websocket client (text frames, ping/pong) ----------
class _WS:
    def __init__(self, host, path, timeout=20):
        raw = socket.create_connection((host, 443), timeout=timeout)
        self.s = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                        f"Sec-WebSocket-Version: 13\r\nUser-Agent: {UA['User-Agent']}\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            c = self.s.recv(1024)
            if not c:
                raise ConnectionError("handshake closed")
            head += c
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("handshake refused")
        self.buf = head.split(b"\r\n\r\n", 1)[1]

    def _read(self, n):
        while len(self.buf) < n:
            c = self.s.recv(65536)
            if not c:
                raise ConnectionError("closed")
            self.buf += c
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text: str, op=1):
        data = text.encode() if isinstance(text, str) else text
        mask = os.urandom(4)
        n = len(data)
        hdr = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        self.s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str | None:
        msg = b""
        while True:
            b0, b1 = self._read(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if n > 2_000_000:
                raise ConnectionError("frame too large")
            mask = self._read(4) if b1 & 0x80 else None
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 8:
                raise ConnectionError("server closed")
            if op == 9:
                self.send(data, op=10)
                continue
            if op == 10:
                continue
            msg += data
            if b0 & 0x80:
                return msg.decode("utf-8", "replace")

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


# ---------- background threads ----------
_PENDING: dict = {}          # mint -> fields, flushed to SQLite every few seconds by the writer


def _queue(mint, **kw):
    with _LOCK:
        cur = _PENDING.setdefault(mint, {})
        cur.update({k: v for k, v in kw.items() if v is not None})
        if len(_PENDING) > MAX_MEM:
            for k in list(_PENDING)[: len(_PENDING) - MAX_MEM]:
                _PENDING.pop(k, None)


def on_message(m: dict):
    if not isinstance(m, dict) or not m.get("mint"):
        return
    STATE["ws_msgs"] += 1
    if m.get("txType") == "create":
        STATE["ws_creates"] += 1
        _queue(m["mint"], symbol=str(m.get("symbol") or "")[:40] or None, name=str(m.get("name") or "")[:80] or None,
               uri=m.get("uri") if isinstance(m.get("uri"), str) else None, source="pumpportal:new")
    elif m.get("txType") == "migrate":
        STATE["ws_migrations"] += 1
        _queue(m["mint"], complete=1, source="pumpportal:migration")


def on_live(rows):
    n = 0
    for x in rows if isinstance(rows, list) else []:
        if not isinstance(x, dict) or not MINT_RE.match(str(x.get("mint") or "")):
            continue
        n += 1
        _queue(x["mint"], symbol=str(x.get("symbol") or "")[:40] or None, name=str(x.get("name") or "")[:80] or None,
               twitter=x.get("twitter") if isinstance(x.get("twitter"), str) else None,
               uri=x.get("metadata_uri") if isinstance(x.get("metadata_uri"), str) else None,
               mc_usd=float(x["usd_market_cap"]) if isinstance(x.get("usd_market_cap"), (int, float)) else None,
               complete=1 if x.get("complete") else None, source="pumpfun:live")
    STATE["live_coins"] = n


def flush(db) -> int:
    with _LOCK:
        items = list(_PENDING.items())
        _PENDING.clear()
    now = time.time()
    for mint, kw in items:
        try:
            upsert(db, mint, now, **kw)
        except sqlite3.Error:
            pass
    if items:
        db.execute("DELETE FROM pump_coins WHERE last_seen < ? AND twitter IS NULL", (now - 48 * 3600,))
        db.commit()
    STATE["seen"] = db.execute("SELECT COUNT(*) FROM pump_coins").fetchone()[0]
    return len(items)


def _ws_loop():
    delay = 1.0
    while not _STOP.is_set():
        t0, ws = time.time(), None
        try:
            ws = _WS(PP_HOST, PP_PATH)
            ws.send(json.dumps({"method": "subscribeNewToken"}))
            ws.send(json.dumps({"method": "subscribeMigration"}))
            ws.s.settimeout(90)
            STATE["ws_connected"] = True
            while not _STOP.is_set():
                raw = ws.recv()
                try:
                    on_message(json.loads(raw))
                except ValueError:
                    pass
        except Exception as e:
            STATE["ws_errors"] += 1
            STATE["ws_last_error"] = type(e).__name__
        finally:
            STATE["ws_connected"] = False
            if ws:
                ws.close()
        delay = 1.0 if time.time() - t0 > 30 else min(60.0, delay * 2)
        _STOP.wait(delay)


def _live_loop(db_path):
    every = max(20, int(os.environ.get("PUMP_POLL_S", "60") or 60))
    while not _STOP.is_set():
        try:
            on_live(_get_json(LIVE_URL, timeout=15))
            STATE["live_polls"] += 1
        except Exception:
            STATE["live_errors"] += 1
        try:
            db = sqlite3.connect(db_path, timeout=10)
            try:
                ensure(db)
                flush(db)
            finally:
                db.close()
        except sqlite3.Error:
            pass
        _STOP.wait(every)


def start(db_path: str, log=print) -> bool:
    if not enabled() or STATE["enabled"]:
        return False
    STATE["enabled"] = True
    threading.Thread(target=_ws_loop, daemon=True, name="pump-ws").start()
    threading.Thread(target=_live_loop, args=(db_path,), daemon=True, name="pump-live").start()
    log("[pump] discovery started (PumpPortal websocket + pump.fun currently-live)")
    return True


def status() -> dict:
    return {k: v for k, v in STATE.items()}


# ---------- scan integration ----------
def discover(client, store, rows: list, now: datetime | None = None, log=print, env=None) -> dict:
    """Look up the freshest discovered pump.fun coins on CoinGecko onchain and append in-range ones to rows (source 'pump').
    Negative results are cached (not indexed yet: 10 min, out of range: 30 min). Coins already in rows are just tagged."""
    from . import mcap, xwatch
    from . import filter as filt
    env = env if env is not None else os.environ
    now = now or datetime.now(timezone.utc)
    db = store.db
    ensure(db)
    try:
        flush(db)
    except sqlite3.Error:
        pass
    cap = int(env.get("PUMP_DISC_MAX", 8) or 8)
    ts = now.timestamp()
    by_tok = {r["token"]: r for r in rows}
    out = {"looked": 0, "added": 0, "known": 0, "out_of_range": 0, "not_found": 0, "added_by_band": {}}
    cands = db.execute("SELECT mint, twitter, mc_usd, status, status_at FROM pump_coins WHERE last_seen > ? "
                       "AND (mc_usd IS NULL OR (mc_usd >= 1500 AND mc_usd <= 600000)) ORDER BY complete DESC, last_seen DESC LIMIT 300", (ts - 2 * 3600,)).fetchall()
    for mint, tw, mc, st, st_at in cands:
        if mint in by_tok:
            srcs = by_tok[mint].setdefault("sources", [])
            if "pump" not in srcs:
                srcs.append("pump")
                out["known"] += 1
            if tw:
                by_tok[mint]["pump_x_url"] = tw
            continue
        if st == "not_found" and st_at and ts - st_at < 600 or st == "out_of_range" and st_at and ts - st_at < 1800:
            continue
        if out["looked"] >= cap:
            break
        out["looked"] += 1
        try:
            r = xwatch.lookup_row(client, mint, now)
        except Exception:
            r = None
        if not r:
            db.execute("UPDATE pump_coins SET status='not_found', status_at=? WHERE mint=?", (ts, mint))
            out["not_found"] += 1
            continue
        mcap.mark([r])
        if filt.cap_reason(r):
            db.execute("UPDATE pump_coins SET status='out_of_range', status_at=?, mc_usd=COALESCE(?, mc_usd) WHERE mint=?", (ts, r.get("cap_usd"), mint))
            out["out_of_range"] += 1
            continue
        r["sources"] = ["pump"]
        if tw:
            r["pump_x_url"] = tw
        rows.append(r)
        by_tok[mint] = r
        band = mcap.tier(r.get("cap_usd"))
        out["added_by_band"][band or "?"] = out["added_by_band"].get(band or "?", 0) + 1
        db.execute("UPDATE pump_coins SET status='added', status_at=?, mc_usd=COALESCE(?, mc_usd) WHERE mint=?", (ts, r.get("cap_usd"), mint))
        out["added"] += 1
    db.commit()
    STATE["scans"] += 1
    for k in ("looked", "added", "known", "out_of_range", "not_found"):
        STATE[k] += out[k]
    for b, n in out["added_by_band"].items():
        STATE["added_by_band"][b] = STATE["added_by_band"].get(b, 0) + n
    if any(out[k] for k in ("looked", "known")):
        log(f"  pump.fun discovery: {out['looked']} looked up, {out['added']} added {out['added_by_band']}, {out['out_of_range']} out of range, {out['not_found']} not indexed yet, {out['known']} already tracked")
    return out
