"""SQLite history store: scans, per-token signals, narratives, category snapshots, enrichment cache.
Used for narrative/token velocity ("is this theme accelerating vs 30 min ago?")."""
from __future__ import annotations
import json, os, sqlite3, time
from datetime import datetime, timezone, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans(id INTEGER PRIMARY KEY, ts TEXT NOT NULL, mode TEXT, tokens INTEGER, api_calls INTEGER);
CREATE TABLE IF NOT EXISTS signals(scan_id INTEGER, token TEXT, pool TEXT, symbol TEXT, name TEXT, score REAL, stage TEXT,
  liq REAL, vol_m15 REAL, vol_h1 REAL, vol_h24 REAL, chg_h1 REAL, age_h REAL, price REAL, flags TEXT);
CREATE TABLE IF NOT EXISTS narratives(scan_id INTEGER, name TEXT, score REAL, members INTEGER, vol_h1 REAL,
  vol_accel REAL, early_share REAL, top TEXT);
CREATE TABLE IF NOT EXISTS categories(scan_id INTEGER, cat_id TEXT, name TEXT, vol_chg_h1 REAL, vol_chg_h6 REAL,
  h24_volume REAL, h24_tx INTEGER);
CREATE TABLE IF NOT EXISTS token_cache(token TEXT PRIMARY KEY, fetched REAL, data TEXT);
CREATE TABLE IF NOT EXISTS source_cache(key TEXT PRIMARY KEY, ts REAL, body TEXT);
CREATE TABLE IF NOT EXISTS confirmations(id INTEGER PRIMARY KEY, token TEXT, ts TEXT, scan_id INTEGER, status TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS lore(token TEXT PRIMARY KEY, ts REAL, data TEXT);
CREATE INDEX IF NOT EXISTS ix_conf ON confirmations(token, id);
CREATE INDEX IF NOT EXISTS ix_sig ON signals(token, scan_id);
CREATE INDEX IF NOT EXISTS ix_nar ON narratives(name, scan_id);
"""


def signal_detail(r: dict) -> str:
    """The JSON blob stored in signals.detail (what /api/overview reads back)."""
    e = {k: v for k, v in (r.get("enrich") or {}).items() if k != "categories"}
    buys, sells, traders, vol, chg, sig = r.get("buys") or {}, r.get("sells") or {}, r.get("traders") or {}, r.get("vol") or {}, r.get("chg") or {}, r.get("sig") or {}
    return json.dumps({"sub": sig.get("sub") or {}, "metrics": sig.get("metrics") or {}, "chg": chg, "fdv": r.get("fdv"), "mcap": r.get("mcap"), "cap_usd": r.get("cap_usd"), "cap_kind": r.get("cap_kind"), "image": r.get("image"),
                       "txns_h1": (buys.get("h1") or 0) + (sells.get("h1") or 0), "buys_h1": buys.get("h1"), "sells_h1": sells.get("h1"), "dex_id": r.get("dex_id"), "traders_h1": traders.get("h1"),
                       "url": r.get("url"), "themes": r.get("themes", []), "theme": r.get("theme"),
                       "theme_evidence": r.get("theme_evidence", []), "enrich": e,
                       "cg_categories": r.get("cg_categories", []), "vol": vol,
                       "stage": sig.get("stage"), "sources": r.get("sources", []), "n_pools": r.get("n_pools"),
                       "enrich_penalty": sig.get("enrich_penalty", 0),
                       # short buy/sell windows for the Low-tier post-mortem gates (scanner/filter.py); absent on rows saved before this change
                       "buys_m5": buys.get("m5"), "sells_m5": sells.get("m5"), "buys_m15": buys.get("m15"), "sells_m15": sells.get("m15"),
                       "high_seen": r.get("high_seen")})

class Store:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")      # dashboard reads while the watcher writes
        self.db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self):
        """Additive migrations so older databases keep working."""
        def cols(t):
            return {r[1] for r in self.db.execute(f"PRAGMA table_info({t})")}
        if "detail" not in cols("signals"):
            self.db.execute("ALTER TABLE signals ADD COLUMN detail TEXT")
        if "members_json" not in cols("narratives"):
            self.db.execute("ALTER TABLE narratives ADD COLUMN members_json TEXT")
        self.db.commit()
        self._remap_themes()

    def _remap_themes(self):
        """Narratives are broad themes (scanner/themes.py). Older scans stored name/word-cluster narratives, so on first open
        (and whenever themes.VERSION changes) the narratives of every stored scan are re-computed from its stored signals
        (name, symbol, CoinGecko category ids), which keeps velocity comparable across old and new scans. The original
        rows are kept once in table narratives_v1."""
        from .themes import VERSION, classify
        from .narratives import score_narratives
        if self.db.execute("PRAGMA user_version").fetchone()[0] >= VERSION:
            return
        self.db.execute("BEGIN IMMEDIATE")                       # one process remaps; the other waits, then sees the new version
        try:
            if self.db.execute("PRAGMA user_version").fetchone()[0] >= VERSION:
                self.db.rollback()
                return
            if (not self.db.execute("SELECT 1 FROM sqlite_master WHERE name='narratives_v1'").fetchone()
                    and self.db.execute("SELECT 1 FROM narratives LIMIT 1").fetchone()):
                self.db.execute("CREATE TABLE narratives_v1 AS SELECT * FROM narratives")
            self.db.execute("DELETE FROM narratives")
            for (sid,) in self.db.execute("SELECT id FROM scans ORDER BY id").fetchall():
                groups: dict[str, list] = {}
                for tok, sym, name, sc, stage, v15, vh1, det in self.db.execute(
                        "SELECT token,symbol,name,score,stage,vol_m15,vol_h1,detail FROM signals WHERE scan_id=?", (sid,)).fetchall():
                    d = json.loads(det) if det else {}
                    e = d.get("enrich") or {}
                    r = {"token": tok, "symbol": sym, "name": name, "sig": {"score": sc, "stage": stage}, "vol": {"m15": v15 or 0, "h1": vh1 or 0}}
                    groups.setdefault(classify(name, sym, e.get("category_ids"), e.get("categories"))["theme"], []).append(r)
                narr = score_narratives(groups)
                self.db.executemany("INSERT INTO narratives(scan_id,name,score,members,vol_h1,vol_accel,early_share,top,members_json) VALUES(?,?,?,?,?,?,?,?,?)", [
                    (sid, n["narrative"], n["score"], n["members"], n["vol_h1"], n["vol_accel"], n["early_share"],
                     json.dumps(n["top"]), json.dumps(n["tokens"])) for n in narr])
            self._remap_alert_themes()
            self.db.execute(f"PRAGMA user_version={int(VERSION)}")
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def _remap_alert_themes(self):
        """v4 theme list: 'Gaming / Anime' became 'Gaming'; 'Holiday / Seasonal' and 'Culture / Memes' were removed. Stored alert rows get the
        coin's theme re-classified from its latest stored signal (a remaining theme, or Other / Unthemed). Theme-rising PREVIEWS of a removed
        theme (dry-run, never sent) are deleted; sent ones stay as history. Per-theme alert state follows the rename."""
        from .themes import classify, REMOVED, RENAMED, OTHER
        have = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "alerts" not in have:
            return
        for old, new in RENAMED.items():
            self.db.execute("UPDATE alerts SET theme=? WHERE theme=?", (new, old))
            if "alert_watch" in have:
                self.db.execute("UPDATE alert_watch SET theme=? WHERE theme=?", (new, old))
            if "alert_theme" in have:
                self.db.execute("DELETE FROM alert_theme WHERE theme=? AND EXISTS(SELECT 1 FROM alert_theme WHERE theme=?)", (old, new))
                self.db.execute("UPDATE alert_theme SET theme=? WHERE theme=?", (new, old))
        gone = sorted(REMOVED)
        q = ",".join("?" * len(gone))
        self.db.execute(f"DELETE FROM alerts WHERE trigger='theme_rising' AND status='dry_run' AND theme IN ({q})", gone)
        if "alert_theme" in have:
            self.db.execute(f"DELETE FROM alert_theme WHERE theme IN ({q})", gone)
        if "alert_watch" in have:
            self.db.execute(f"UPDATE alert_watch SET theme=? WHERE theme IN ({q})", [OTHER] + gone)
        for aid, tok in self.db.execute(f"SELECT id, token FROM alerts WHERE theme IN ({q})", gone).fetchall():
            r = self.db.execute("SELECT name,symbol,detail FROM signals WHERE token=? ORDER BY scan_id DESC LIMIT 1", (tok,)).fetchone()
            th = OTHER
            if r:
                e = (json.loads(r[2]) if r[2] else {}).get("enrich") or {}
                th = classify(r[0], r[1], e.get("category_ids"), e.get("categories"))["theme"]
            self.db.execute("UPDATE alerts SET theme=? WHERE id=?", (th, aid))

    # ---- enrichment cache -------------------------------------------------
    def cache_get(self, token, ttl_min):
        r = self.db.execute("SELECT fetched, data FROM token_cache WHERE token=?", (token,)).fetchone()
        if not r:
            return None
        data = json.loads(r[1])
        if data.get("_v", 1) < 3:                     # written by older summarise() semantics
            return None
        if data.get("_partial"):                      # incomplete (e.g. no holder data yet): retry after 10 min
            ttl_min = min(ttl_min, 10)
        return data if time.time() - r[0] < ttl_min * 60 else None

    def cache_put(self, token, data):
        self.db.execute("INSERT OR REPLACE INTO token_cache VALUES(?,?,?)", (token, time.time(), json.dumps(data)))
        self.db.commit()

    # ---- writes -----------------------------------------------------------
    def mark_high_seen(self, rows) -> None:
        """Set r['high_seen'] = the highest price recorded for this token in earlier scans, or its current price if higher.
        Tailwind only sees a coin from its first scan, so this is the high since first seen, not always since launch. No extra API calls."""
        for r in rows:
            try:
                prev = self.db.execute("SELECT MAX(price) FROM signals WHERE token=? AND price IS NOT NULL", (r.get("token"),)).fetchone()[0]
            except sqlite3.Error:
                prev = None
            cur_p = r.get("price_usd") if r.get("price_usd") is not None else r.get("price")
            vals = [float(v) for v in (prev, cur_p) if isinstance(v, (int, float)) and v > 0]
            r["high_seen"] = max(vals) if vals else None

    def save_scan(self, ts: datetime, mode, rows, narratives, categories, api_calls) -> int:
        self.mark_high_seen(rows)
        cur = self.db.execute("INSERT INTO scans(ts,mode,tokens,api_calls) VALUES(?,?,?,?)",
                              (ts.isoformat(), mode, len(rows), api_calls))
        sid = cur.lastrowid
        self.db.executemany("INSERT INTO signals(scan_id,token,pool,symbol,name,score,stage,liq,vol_m15,vol_h1,vol_h24,chg_h1,age_h,price,flags,detail) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (sid, r["token"], r["pool"], r["symbol"], r["name"], r["sig"]["score"], r["sig"]["stage"], r["liq"],
             r["vol"]["m15"], r["vol"]["h1"], r["vol"]["h24"], r["chg"]["h1"], r["age_h"], r["price_usd"],
             ",".join(r["sig"]["flags"]), signal_detail(r)) for r in rows])
        self.db.executemany("INSERT INTO narratives(scan_id,name,score,members,vol_h1,vol_accel,early_share,top,members_json) "
                            "VALUES(?,?,?,?,?,?,?,?,?)", [
            (sid, n["narrative"], n["score"], n["members"], n["vol_h1"], n["vol_accel"], n["early_share"],
             json.dumps(n["top"]), json.dumps(n.get("tokens", []))) for n in narratives])
        self.db.executemany("INSERT INTO categories VALUES(?,?,?,?,?,?,?)", [
            (sid, c["id"], c["name"], c["vol_chg_h1"], c["vol_chg_h6"], c["h24_volume"], c["h24_tx"]) for c in categories])
        self.db.commit()
        return sid

    def latest_scan_id(self) -> int | None:
        r = self.db.execute("SELECT id FROM scans ORDER BY id DESC LIMIT 1").fetchone()
        return r[0] if r else None

    def ensure_scan(self, ts: datetime | None = None, mode: str = "fast") -> int:
        """The latest scan id, or a new empty scan so a fast-lane / instant coin can appear before the first full scan finishes."""
        sid = self.latest_scan_id()
        if sid:
            return sid
        ts = ts or datetime.now(timezone.utc)
        cur = self.db.execute("INSERT INTO scans(ts,mode,tokens,api_calls) VALUES(?,?,?,?)", (ts.isoformat(), mode, 0, 0))
        self.db.commit()
        return cur.lastrowid

    def upsert_signal(self, sid: int, r: dict) -> None:
        """Insert or replace one coin on an existing scan so it shows up on the next /api/overview without waiting for a full scan."""
        tok = r["token"]
        self.mark_high_seen([r])
        self.db.execute("DELETE FROM signals WHERE scan_id=? AND token=?", (sid, tok))
        self.db.execute("INSERT INTO signals(scan_id,token,pool,symbol,name,score,stage,liq,vol_m15,vol_h1,vol_h24,chg_h1,age_h,price,flags,detail) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (sid, tok, r["pool"], r["symbol"], r["name"], r["sig"]["score"], r["sig"]["stage"], r["liq"],
                         (r.get("vol") or {}).get("m15"), (r.get("vol") or {}).get("h1"), (r.get("vol") or {}).get("h24"),
                         (r.get("chg") or {}).get("h1"), r.get("age_h"), r.get("price_usd"),
                         ",".join((r.get("sig") or {}).get("flags") or []), signal_detail(r)))
        self.db.execute("UPDATE scans SET tokens=(SELECT COUNT(*) FROM signals WHERE scan_id=?) WHERE id=?", (sid, sid))
        self.db.commit()

    def scan_tokens(self, sid: int) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT token FROM signals WHERE scan_id=?", (sid,))}


    # ---- per-token history, source cache, confirmations ---------------------------
    def token_history(self, token: str, limit: int = 400) -> list[dict]:
        """Snapshots of one token across stored scans, oldest first (used for the coin story arc and holder growth)."""
        out = []
        for sid, ts, score, stage, liq, price, vol_h1, chg, age_h, detail in self.db.execute(
                "SELECT g.scan_id, s.ts, g.score, g.stage, g.liq, g.price, g.vol_h1, g.chg_h1, g.age_h, g.detail FROM signals g "
                "JOIN scans s ON s.id=g.scan_id WHERE g.token=? ORDER BY g.scan_id DESC LIMIT ?", (token, limit)):
            try:
                d = json.loads(detail) if detail else {}
            except Exception:
                d = {}
            e = d.get("enrich") or {}
            out.append({"scan": sid, "ts": ts, "score": score, "stage": stage, "liq": liq, "price": price, "vol_h1": vol_h1, "chg_h1": chg,
                        "age_h": age_h, "fdv": d.get("fdv"), "holders": e.get("holder_count"), "sources": d.get("sources"), "n_pools": d.get("n_pools")})
        return out[::-1]

    def src_get(self, key: str, ttl_s: float):
        r = self.db.execute("SELECT ts, body FROM source_cache WHERE key=?", (key,)).fetchone()
        if r and time.time() - r[0] < ttl_s:
            try:
                return json.loads(r[1])
            except Exception:
                return None
        return None

    def src_put(self, key: str, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO source_cache(key,ts,body) VALUES(?,?,?)", (key, time.time(), json.dumps(value)))
        self.db.commit()

    def lore_get(self, token: str):
        r = self.db.execute("SELECT data FROM lore WHERE token=?", (token,)).fetchone()
        try:
            return json.loads(r[0]) if r else None
        except Exception:
            return None

    def lore_put(self, token: str, data: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO lore(token,ts,data) VALUES(?,?,?)", (token, time.time(), json.dumps(data)))
        self.db.commit()

    def conf_put(self, token: str, scan_id, data: dict) -> None:
        self.db.execute("INSERT INTO confirmations(token,ts,scan_id,status,data) VALUES(?,?,?,?,?)",
                        (token, data.get("checked_at") or datetime.now(timezone.utc).isoformat(), scan_id, data.get("status"), json.dumps(data)))
        self.db.commit()

    def conf_get(self, token: str, max_age_min: float | None = None):
        r = self.db.execute("SELECT ts, data FROM confirmations WHERE token=? ORDER BY id DESC LIMIT 1", (token,)).fetchone()
        if not r:
            return None
        if max_age_min is not None:
            try:
                if (datetime.now(timezone.utc) - datetime.fromisoformat(r[0])).total_seconds() > max_age_min * 60:
                    return None
            except Exception:
                return None
        try:
            return json.loads(r[1])
        except Exception:
            return None

    def conf_latest_map(self) -> dict:
        """token -> status of the latest confirmation (for table badges and the Confirmed chip)."""
        return {t: s for t, s in self.db.execute(
            "SELECT token, status FROM confirmations WHERE id IN (SELECT MAX(id) FROM confirmations GROUP BY token)")}

    # ---- velocity ---------------------------------------------------------
    def _scan_near(self, before: datetime, minutes: int, exclude_id=None):
        """Scan closest to (before - minutes), but not newer than `before`."""
        target = before - timedelta(minutes=minutes)
        rows = self.db.execute("SELECT id, ts FROM scans WHERE ts < ? AND id IS NOT ? ORDER BY ts DESC LIMIT 400",
                               (before.isoformat(), exclude_id)).fetchall()
        best = None
        for sid, ts in rows:
            d = abs((datetime.fromisoformat(ts) - target).total_seconds())
            if best is None or d < best[1]:
                best = (sid, d, ts)
        # only accept if within ~40% of the requested lookback
        if best and best[1] <= minutes * 60 * 0.4:
            return best[0], best[2]
        return None

    def narrative_velocity(self, now: datetime, narratives: list[dict], lookback_min=30):
        """Annotate each narrative with change vs. `lookback_min` ago (score, members, volume)."""
        ref = self._scan_near(now, lookback_min)
        last = self._scan_near(now, 5)
        n_scans = self.db.execute("SELECT COUNT(*) FROM scans").fetchone()[0]
        for n in narratives:
            n["velocity"] = None
            if not ref:
                continue
            r = self.db.execute("SELECT score, members, vol_h1 FROM narratives WHERE scan_id=? AND name=?",
                                (ref[0], n["narrative"])).fetchone()
            if r is None:
                n["velocity"] = {"since": ref[1], "new": True, "score_delta": None, "members_delta": n["members"],
                                 "vol_pct": None, "label": "NEW"}
                continue
            sd = round(n["score"] - r[0], 1)
            vp = round(100 * (n["vol_h1"] - r[2]) / max(r[2], 1), 1)
            label = "RISING" if (sd >= 5 or (n["members"] > r[1] and sd >= 0)) else ("COOLING" if sd <= -5 else "STEADY")
            n["velocity"] = {"since": ref[1], "new": False, "score_delta": sd, "members_delta": n["members"] - r[1],
                             "vol_pct": vp, "label": label}
        return {"history_scans": n_scans, "lookback_min": lookback_min, "ref_scan": ref[1] if ref else None}

    def token_velocity(self, now: datetime, rows: list[dict], lookback_min=30):
        ref = self._scan_near(now, lookback_min)
        for r in rows:
            r["velocity"] = None
            if not ref:
                continue
            old = self.db.execute("SELECT score FROM signals WHERE scan_id=? AND token=?", (ref[0], r["token"])).fetchone()
            r["velocity"] = {"new": True, "score_delta": None} if old is None else \
                {"new": False, "score_delta": round(r["sig"]["score"] - old[0], 1)}

    def narrative_history(self, name_like: str, limit=24):
        return self.db.execute(
            "SELECT s.ts, n.score, n.members, n.vol_h1 FROM narratives n JOIN scans s ON s.id=n.scan_id "
            "WHERE n.name LIKE ? ORDER BY s.id DESC LIMIT ?", (f"%{name_like}%", limit)).fetchall()

    def stats(self):
        q = lambda t: self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        first = self.db.execute("SELECT MIN(ts), MAX(ts) FROM scans").fetchone()
        return {"scans": q("scans"), "signals": q("signals"), "narratives": q("narratives"), "first": first[0], "last": first[1]}
