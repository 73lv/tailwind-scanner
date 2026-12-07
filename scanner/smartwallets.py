"""Smart-wallet tracking: wallets with a record of getting into winners early, used to separate good coins from bad.

Two sources, one table (smart_wallets: address, label, source 'auto'|'manual', score, wins, last_seen):
  auto    built from coins that ran hard (>= WIN_MULT x from first seen in our DB, or now >= WIN_CAP, or a young trending pool above WIN_CAP):
          CoinGecko top traders of each winner; a wallet qualifies in a winner when it realised a real profit with a high return on what it put in
          (and bought below the winner's current price); wallets that qualify in 2+ winners are kept. LPs, programs, exchanges, bots (huge tx counts), bundles
          (3+ wallets that put in the same USD amount in one coin) and wallets present in every token are dropped. Rebuilt at most every REFRESH_H hours, capped at BUILD_MAX_CALLS calls.
  manual  config/smart_wallets.txt ('address[,label]' per line) plus the SMART_WALLETS env var (entries separated by ';' or new lines).
          Manual wallets always win over an auto entry for the same address.

Per coin (in-range candidates only): one top-traders call (top 50 by USD bought), cached CHECK_TTL_MIN minutes, at most MAX_CHECKS fresh calls per scan.
  smart = {buyers, holders, sellers, net, wallets:[{address, label, action}]}   (action: holding | sold)
  boost : at least one tracked wallet still holds and net > 0   -> sorts ahead inside its strength tier
  dumped: tracked wallets sold most of their position and net <= 0 -> junk with reason 'smart wallets sold'
  none found / no data / API failure is neutral, never junk.
No key is read or logged here; everything goes through the scanner's CoinGecko client.
"""
from __future__ import annotations
import json, math, os, re, time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANUAL_FILE = os.path.join(HERE, "config", "smart_wallets.txt")

REFRESH_H = 6.0              # auto list rebuild interval
BUILD_MAX_CALLS = 75         # API calls one rebuild may spend (up to 5 pool lists + the rest on winners' top traders)
WIN_MULT = 5.0               # a winner ran at least this much from first seen in our DB ...
WIN_CAP = 500_000.0          # ... or is now above this cap
WIN_CAP_MAX = 20_000_000.0    # above this it is a large established token, not a memecoin winner
WIN_MULT_MIN_CAP = 100_000.0 # a 5x only counts when the coin also got to a real cap
WIN_AGE_D = 30.0             # winners must be younger than this (a young coin that ran, not an old blue chip)
MIN_PNL = 500.0              # realised profit a wallet needs in a winner (USD)
MIN_ROI = 1.0                # (realised + unrealised) / USD bought, 1.0 = doubled its money
MAX_TXS = 200                # buys + sells above this = bot / market maker / bundler
MIN_WINS = 2
MAX_AUTO = 300
CHECK_TTL_MIN = 30.0
MAX_CHECKS = 12              # fresh per-coin lookups per scan
DUST_USD = 5.0               # a wallet that put in less than this is ignored on a coin
SOLD_FRAC = 0.8              # sold at least this share of what it bought = sold most of its position
INFRA_RE = re.compile(r"\b(lp|pool|amm|program|exchange|cex|market maker|vault|burn|bundl|bot|mev|router|aggregator)\b", re.I)
B58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
REASON_SMART_SOLD = "smart wallets sold"

SCHEMA = """
CREATE TABLE IF NOT EXISTS smart_wallets(address TEXT PRIMARY KEY, label TEXT, source TEXT NOT NULL, score REAL, wins INTEGER, last_seen TEXT);
CREATE TABLE IF NOT EXISTS smart_checks(token TEXT PRIMARY KEY, ts REAL, data TEXT);
CREATE TABLE IF NOT EXISTS smart_state(key TEXT PRIMARY KEY, val TEXT);
"""


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def short(addr: str) -> str:
    return addr if len(addr) <= 9 else f"{addr[:4]}…{addr[-4:]}"


def init(store) -> None:
    store.db.executescript(SCHEMA)


def _state_get(store, key, default=None):
    r = store.db.execute("SELECT val FROM smart_state WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def _state_put(store, key, val) -> None:
    store.db.execute("INSERT OR REPLACE INTO smart_state(key,val) VALUES(?,?)", (key, str(val)))
    store.db.commit()


# ---- manual list -----------------------------------------------------------------------------------------------------------
def parse_manual(text: str) -> list[tuple[str, str | None]]:
    """'address[,label]' per line (or ';' separated). '#' starts a comment. Invalid addresses are skipped."""
    out, seen = [], set()
    for line in re.split(r"[;\n]", text or ""):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        addr, _, label = line.partition(",")
        addr, label = addr.strip(), label.strip() or None
        if B58.match(addr) and addr not in seen:
            seen.add(addr)
            out.append((addr, label))
    return out


def manual_wallets(env=None, path: str | None = None) -> list[tuple[str, str | None]]:
    env = os.environ if env is None else env
    path = path or env.get("SMART_WALLETS_FILE") or MANUAL_FILE
    text = ""
    try:
        with open(path) as fh:
            text = fh.read()
    except OSError:
        pass
    return parse_manual(text + "\n" + (env.get("SMART_WALLETS") or ""))


def sync_manual(store, env=None, path: str | None = None, now: datetime | None = None) -> int:
    """Merge the file + env wallets as source 'manual' (replacing stale manual rows). A manual wallet replaces an auto row for the same address."""
    init(store)
    cur = manual_wallets(env, path)
    ts = (now or datetime.now(timezone.utc)).isoformat()
    keep = {a for a, _ in cur}
    for (a,) in store.db.execute("SELECT address FROM smart_wallets WHERE source='manual'").fetchall():
        if a not in keep:
            store.db.execute("DELETE FROM smart_wallets WHERE address=?", (a,))
    for a, label in cur:
        store.db.execute("INSERT OR REPLACE INTO smart_wallets(address,label,source,score,wins,last_seen) VALUES(?,?,?,?,?,?)", (a, label, "manual", 100.0, 0, ts))
    store.db.commit()
    return len(cur)


def wallet_map(store) -> dict[str, dict]:
    init(store)
    return {a: {"label": l, "source": s, "score": sc, "wins": w} for a, l, s, sc, w in
            store.db.execute("SELECT address,label,source,score,wins FROM smart_wallets")}


def counts(store) -> dict:
    init(store)
    q = lambda s: store.db.execute("SELECT COUNT(*) FROM smart_wallets WHERE source=?", (s,)).fetchone()[0]
    return {"auto": q("auto"), "manual": q("manual"), "last_build": _state_get(store, "auto_built_at"), "last_build_calls": _state_get(store, "auto_build_calls")}


# ---- CoinGecko ---------------------------------------------------------------------------------------------------------------
def _traders(client, token: str, sort: str, n: int = 50, labels: bool = False):
    """Top traders of a Solana token (CoinGecko Analyst+, beta). -> list of trader dicts, or None when the call failed."""
    params = {"traders": n, "sort": sort}
    if labels:
        params["include_address_label"] = "true"
    d = client.get(f"networks/solana/tokens/{token}/top_traders", **params)
    t = (((d or {}).get("data") or {}).get("attributes") or {}).get("traders")
    return t if isinstance(t, list) else None


def _pool_winners(client, now: datetime, wide: bool = True) -> list[dict]:
    """Young pools that are now above WIN_CAP: 24h trending (3 pages) + most active by 24h tx count (2 pages); 1 page each when wide=False."""
    out = []
    reqs = [("networks/solana/trending_pools", {"duration": "24h", "include": "base_token", "page": p}) for p in ((1, 2, 3) if wide else (1,))]
    reqs += [("networks/solana/pools", {"sort": "h24_tx_count_desc", "include": "base_token", "page": p}) for p in ((1, 2) if wide else (1,))]
    for path, kw in reqs:
        d = client.get(path, **kw)
        for p in ((d or {}).get("data") or []):
            a = p.get("attributes") or {}
            tok = (((p.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
            tok = tok.split("_", 1)[1] if tok.startswith("solana_") else None
            cap = _f(a.get("market_cap_usd")) or _f(a.get("fdv_usd"))
            try:
                created = datetime.fromisoformat((a.get("pool_created_at") or "").replace("Z", "+00:00"))
                age_d = (now - created).total_seconds() / 86400
            except ValueError:
                age_d = None
            if tok and cap and WIN_CAP <= cap <= WIN_CAP_MAX and age_d is not None and age_d <= WIN_AGE_D:
                out.append({"token": tok, "pool": a.get("address"), "price": _f(a.get("base_token_price_usd")), "cap": cap, "why": f"pool now ${cap/1e3:,.0f}K"})
    return out


def _db_winners(store) -> list[dict]:
    """Coins in our own history that ran >= WIN_MULT x from first seen, or are now above WIN_CAP (and young)."""
    rows = store.db.execute(
        "SELECT g.token, g.pool, g.price, g.age_h, g.detail, (SELECT price FROM signals WHERE token=g.token AND price>0 ORDER BY scan_id ASC LIMIT 1) "
        "FROM signals g WHERE g.scan_id=(SELECT MAX(scan_id) FROM signals s2 WHERE s2.token=g.token) AND g.price>0").fetchall()
    out = []
    for tok, pool, px, age_h, detail, first_px in rows:
        try:
            d = json.loads(detail) if detail else {}
        except ValueError:
            d = {}
        cap = _f(d.get("cap_usd")) or _f(d.get("mcap")) or _f(d.get("fdv"))
        mult = (px / first_px) if first_px else 0
        young = age_h is None or age_h <= WIN_AGE_D * 24
        big = bool(cap) and WIN_CAP <= cap <= WIN_CAP_MAX
        ran = mult >= WIN_MULT and bool(cap) and WIN_MULT_MIN_CAP <= cap <= WIN_CAP_MAX
        if young and (ran or big):
            out.append({"token": tok, "pool": pool, "price": px, "cap": cap, "mult": mult, "why": f"{mult:.0f}x from first seen" if ran else f"now ${(cap or 0)/1e3:,.0f}K"})
    return out


def qualifies(t: dict, ref_price: float | None) -> tuple[bool, float]:
    """(is an early profitable buyer, realised pnl). Pure function of one top-traders row."""
    real, unreal = _f(t.get("realized_pnl_usd")), _f(t.get("unrealized_pnl_usd")) or 0.0
    buy = _f(t.get("total_buy_usd"))
    txs = (t.get("total_buy_count") or 0) + (t.get("total_sell_count") or 0)
    if real is None or not buy or buy <= 0 or txs > MAX_TXS or real < MIN_PNL:
        return False, real or 0.0
    if (real + unreal) / buy < MIN_ROI:
        return False, real
    avg = _f(t.get("average_buy_price_usd"))
    if ref_price and avg and avg > 0.6 * ref_price:          # not early: it bought close to (or above) where the coin is now
        return False, real
    return True, real


def bundled(traders: list[dict], min_group: int = 3, tol: float = 0.015) -> set[str]:
    """Wallets that put in (almost) the same USD amount as 2+ others in one coin: a bundle funded from one source, not independent skill."""
    rows = sorted(((_f(t.get("total_buy_usd")) or 0.0, t.get("address")) for t in traders if (_f(t.get("total_buy_usd")) or 0.0) >= 500), key=lambda x: x[0])
    out, grp = set(), []
    for amt, a in rows + [(float("inf"), None)]:
        if grp and (a is None or amt > grp[-1][0] * (1 + tol)):
            if len(grp) >= min_group:
                out.update(x[1] for x in grp)
            grp = []
        if a is not None:
            grp.append((amt, a))
    return out


def _is_infra(t: dict, excluded: set[str]) -> bool:
    return t.get("address") in excluded or bool(INFRA_RE.search(f"{t.get('label') or ''} {t.get('type') or ''} {t.get('name') or ''}"))


def build_auto(store, client, now: datetime | None = None, max_calls: int | None = None, log=lambda *a, **k: None) -> dict:
    """Rebuild the auto list from winners. Returns stats; replaces the 'auto' rows."""
    init(store)
    now = now or datetime.now(timezone.utc)
    max_calls = max_calls or int(os.environ.get("SMART_BUILD_MAX_CALLS", BUILD_MAX_CALLS))
    c0 = getattr(client, "calls", 0)
    winners = {w["token"]: w for w in _db_winners(store)}
    for w in _pool_winners(client, now, wide=max_calls >= 20):
        winners.setdefault(w["token"], w)
    ranked = sorted(winners.values(), key=lambda w: -(math.log10(max(w.get("mult") or 1, 1)) + math.log10(max(w.get("cap") or 1, 1))))
    budget = max(0, max_calls - (getattr(client, "calls", 0) - c0))
    pools = {w["pool"] for w in winners.values() if w.get("pool")}
    lists = []                                   # (winner, traders)
    for w in ranked[:budget]:
        t = _traders(client, w["token"], "realized_pnl_usd_desc", 50, labels=True)
        if t:
            lists.append((w, t))
    appear: dict[str, int] = {}
    for _, t in lists:
        for x in t:
            appear[x.get("address")] = appear.get(x.get("address"), 0) + 1
    excluded = pools | {w["token"] for w in winners.values()}
    n = len(lists)
    agg: dict[str, dict] = {}
    for w, t in lists:
        bundle = bundled(t)
        for x in t:
            a = x.get("address")
            if not a or a in bundle or _is_infra(x, excluded):
                continue
            ok, real = qualifies(x, w.get("price"))
            if ok:
                g = agg.setdefault(a, {"wins": 0, "pnl": 0.0, "tokens": []})
                g["wins"] += 1
                g["pnl"] += real
                g["tokens"].append(w["token"])
    manual = {a for a, _ in manual_wallets()}
    rows = []
    for a, g in agg.items():
        if g["wins"] < MIN_WINS or a in manual:
            continue
        if n >= 4 and appear.get(a, 0) >= 0.9 * n:           # present in every token: infrastructure, not skill
            continue
        rows.append((a, None, "auto", round(g["wins"] * 10 + math.log10(1 + g["pnl"]), 2), g["wins"], now.isoformat(), g))
    rows.sort(key=lambda r: -r[3])
    rows = rows[:MAX_AUTO]
    store.db.execute("DELETE FROM smart_wallets WHERE source='auto'")
    store.db.executemany("INSERT OR REPLACE INTO smart_wallets(address,label,source,score,wins,last_seen) VALUES(?,?,?,?,?,?)", [r[:6] for r in rows])
    calls = getattr(client, "calls", 0) - c0
    _state_put(store, "auto_built_at", now.isoformat())
    _state_put(store, "auto_build_calls", calls)
    store.db.commit()
    return {"winners": len(winners), "winners_fetched": n, "wallets": len(rows), "calls": calls,
            "examples": [{"address": r[0], "wins": r[4], "score": r[3], "pnl": round(r[6]["pnl"]), "tokens": r[6]["tokens"]} for r in rows[:5]]}


def refresh(store, client, now: datetime | None = None, force: bool = False, env=None, log=lambda *a, **k: None) -> dict:
    """Merge the manual list; rebuild the auto list when it is older than REFRESH_H (a pro / demo key is needed for the traders endpoint)."""
    env = os.environ if env is None else env
    now = now or datetime.now(timezone.utc)
    sync_manual(store, env, now=now)
    out = {"built": False}
    last = _state_get(store, "auto_built_at")
    age_h = None
    try:
        age_h = (now - datetime.fromisoformat(last)).total_seconds() / 3600 if last else None
    except ValueError:
        pass
    if env.get("SMART_AUTO", "true").lower() in ("0", "false", "no", "off"):
        return out
    if force or age_h is None or age_h >= float(env.get("SMART_REFRESH_H", REFRESH_H)):
        out = {"built": True, **build_auto(store, client, now, log=log)}
    return out


# ---- per coin ----------------------------------------------------------------------------------------------------------------
def evaluate(traders: list[dict], wallets: dict[str, dict]) -> dict:
    """Which tracked wallets are in this coin and what are they doing. Pure function."""
    found = []
    for t in traders or []:
        w = wallets.get(t.get("address"))
        if not w:
            continue
        buy_usd, bought = _f(t.get("total_buy_usd")) or 0.0, _f(t.get("total_buy_token_amount")) or 0.0
        if buy_usd < DUST_USD or bought <= 0:
            continue
        sold = (_f(t.get("total_sell_token_amount")) or 0.0) / bought
        action = "sold" if sold >= SOLD_FRAC else "holding"
        found.append({"address": short(t["address"]), "label": w.get("label"), "action": action, "source": w.get("source")})
    holders = sum(1 for f in found if f["action"] == "holding")
    sellers = sum(1 for f in found if f["action"] == "sold")
    return {"buyers": len(found), "holders": holders, "sellers": sellers, "net": holders - sellers, "wallets": found[:8]}


def is_boost(smart: dict | None) -> bool:
    return bool(smart) and smart.get("holders", 0) >= 1 and smart.get("net", 0) > 0


def is_dump(smart: dict | None) -> bool:
    """Junk only when sellers outnumber holders (an even split is neutral). Sellers already means sold 80%+ of the position."""
    return bool(smart) and smart.get("sellers", 0) > smart.get("holders", 0)


def cached(store, token: str, ttl_min: float = 24 * 60) -> dict | None:
    """The stored per-coin result (None when never checked or older than ttl_min). Used by the dashboard, no API calls."""
    try:
        r = store.db.execute("SELECT ts, data FROM smart_checks WHERE token=?", (token,)).fetchone()
    except Exception:
        return None
    if not r or time.time() - r[0] > ttl_min * 60:
        return None
    try:
        return json.loads(r[1])
    except ValueError:
        return None


def collect(store, client, rows: list[dict], now: datetime | None = None, env=None, log=lambda *a, **k: None) -> dict:
    """Scan hook. rows = in-range scan rows (best first). Sets r['smart'] on every row that has a cached or fresh check. Returns counters."""
    env = os.environ if env is None else env
    stats = {"enabled": True, "tracked": 0, "auto": 0, "manual": 0, "checked": 0, "cached": 0, "failed": 0, "boosted": 0, "dumped": 0, "calls": 0, "build": None}
    if env.get("SMART_ENABLED", "true").lower() in ("0", "false", "no", "off"):
        stats["enabled"] = False
        return stats
    init(store)
    c0 = getattr(client, "calls", 0)
    try:
        stats["build"] = refresh(store, client, now, env=env, log=log) if getattr(client, "mode", "") != "coingecko-keyless" else None
    except Exception as e:                          # smart wallets must never break a scan
        log(f"  smart wallets: list refresh failed ({type(e).__name__})")
        sync_manual(store, env)
    wallets = wallet_map(store)
    cnt = counts(store)
    stats.update(tracked=len(wallets), auto=cnt["auto"], manual=cnt["manual"])
    if not wallets or getattr(client, "mode", "") == "coingecko-keyless":
        stats["calls"] = getattr(client, "calls", 0) - c0
        return stats
    ttl = float(env.get("SMART_CHECK_TTL_MIN", CHECK_TTL_MIN))
    cap = int(env.get("SMART_MAX_CHECKS", MAX_CHECKS))
    for r in rows:
        tok = r.get("token")
        if not tok:
            continue
        hit = cached(store, tok, ttl)
        if hit is not None:
            r["smart"] = hit
            stats["cached"] += 1
        elif stats["checked"] + stats["failed"] < cap:
            t = _traders(client, tok, "total_buy_usd_desc", 50)
            if t is None:
                stats["failed"] += 1
                r["smart"] = cached(store, tok)      # an older result beats nothing
                continue
            r["smart"] = evaluate(t, wallets)
            store.db.execute("INSERT OR REPLACE INTO smart_checks(token,ts,data) VALUES(?,?,?)", (tok, time.time(), json.dumps(r["smart"])))
            store.db.commit()
            stats["checked"] += 1
        else:
            r["smart"] = cached(store, tok)
        stats["boosted"] += is_boost(r.get("smart"))
        stats["dumped"] += is_dump(r.get("smart"))
    stats["calls"] = getattr(client, "calls", 0) - c0
    _state_put(store, "last_scan_calls", stats["calls"])
    return stats


# ---- wording / UI ------------------------------------------------------------------------------------------------------------
def signs_phrase(smart: dict | None) -> str | None:
    """'smart money, 3 tracked wallets hold it' (only when true: tracked wallets still hold and net > 0), else None."""
    if not is_boost(smart):
        return None
    n = smart["holders"]
    return f"smart money, {n} tracked wallet{'s' if n != 1 else ''} {'hold' if n != 1 else 'holds'} it"


def card_view(smart: dict | None) -> dict | None:
    """Small tag for the card: None when there is nothing to show."""
    if not smart or not smart.get("buyers"):
        return None
    tone = "in" if is_boost(smart) else ("out" if is_dump(smart) else "mixed")
    return {"tone": tone, "holders": smart.get("holders", 0), "sellers": smart.get("sellers", 0), "buyers": smart.get("buyers", 0)}
