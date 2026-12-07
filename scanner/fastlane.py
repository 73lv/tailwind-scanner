"""Lightweight 120-second lane: only CoinGecko onchain new_pools (1-2 calls), then any in-tier
coin with enough liquidity and buys > sells is added to the latest scan immediately.

Full enrichment runs on the next full scan. Every call is counted against TAILWIND_DAILY_CALL_BUDGET.
FAST_SCAN_INTERVAL (default 120s) and FAST_SCAN_PAGES (default 1, max 2) are the knobs."""
from __future__ import annotations
import os
from datetime import datetime, timezone
from . import filter as filt
from . import mcap
from . import guard
from .collect import normalise
from .scoring import score_pool
from .store import Store

LOCK = __import__("threading").Lock()   # shared with the full scan loop so the two writers do not overlap


def interval(env=None) -> int:
    env = os.environ if env is None else env
    try:
        n = int(env.get("FAST_SCAN_INTERVAL") or 120)
    except ValueError:
        n = 120
    return max(30, n)


def pages(env=None) -> int:
    env = os.environ if env is None else env
    try:
        n = int(env.get("FAST_SCAN_PAGES") or 1)
    except ValueError:
        n = 1
    return 1 if n < 1 else (2 if n > 2 else n)


def daily_calls(env=None) -> int:
    """Estimated CoinGecko calls per UTC day for the fast lane alone (pages × 86400 / interval)."""
    return pages(env) * (86400 // interval(env))


def _n(d, *path):
    cur = d
    for k in path:
        cur = (cur or {}).get(k) if isinstance(cur, dict) else None
    try:
        return None if cur is None else float(cur)
    except (TypeError, ValueError):
        return None


def buying(row: dict) -> bool:
    """True when buys beat sells in the last 5 minutes or the last hour (missing windows are ignored)."""
    buys, sells = row.get("buys") or {}, row.get("sells") or {}
    ok = False
    for w in ("m5", "h1"):
        b, s = buys.get(w), sells.get(w)
        if b is None and s is None:
            continue
        if (b or 0) > (s or 0):
            ok = True
        else:
            # a window that exists but is not buying does not fail the other window
            pass
    if not ok:
        # also accept a 15m window when 5m is missing (some payloads skip m5)
        b, s = buys.get("m15"), sells.get("m15")
        if b is not None or s is not None:
            ok = (b or 0) > (s or 0)
    return ok


def eligible(row: dict) -> bool:
    """In a live cap tier, liquidity at or above the tier floor, and buys > sells in 5m or 1h."""
    if not filt.in_range(row):
        return False
    band = filt.band_of(row) or "low"
    liq = _n(row, "liq")
    if liq is None or liq < filt.junk_min_liq(band=band):
        return False
    return buying(row)


def fetch_new(client, network="solana", n_pages=1, now=None, log=print) -> list[dict]:
    """1-2 new_pools pages → normalised rows (one per token, deepest pool)."""
    now = now or datetime.now(timezone.utc)
    by_tok: dict[str, dict] = {}
    for p in range(1, n_pages + 1):
        try:
            resp = client.new_pools(network, p)
        except Exception:
            log(f"  [fast] new_pools page {p} failed")
            continue
        if not resp or not isinstance(resp, dict):
            log(f"  [fast] new_pools page {p}: unavailable")
            continue
        tokens = {i["id"]: i["attributes"] for i in resp.get("included", []) if i.get("type") == "token"}
        n = 0
        for pool in resp.get("data") or []:
            try:
                row = normalise(pool, tokens, f"fast_p{p}", now)
            except Exception:
                row = None
            if not row:
                continue
            srcs = row.setdefault("sources", [])
            if "fast" not in srcs:
                srcs.append("fast")
            cur = by_tok.get(row["token"])
            if cur is None or row["liq"] > cur["liq"]:
                if cur:
                    row["sources"] = sorted(set(srcs + cur.get("sources") or []))
                by_tok[row["token"]] = row
            n += 1
        log(f"  [fast] new_p{p}: {n} pools")
    return list(by_tok.values())


def prepare(rows: list[dict]) -> list[dict]:
    """Score, mark cap, keep only eligible coins."""
    if not rows:
        return []
    mcap.mark(rows)
    kept = []
    for r in rows:
        r["sig"] = score_pool(r)
        r["ca"] = r["token"]
        if eligible(r):
            kept.append(r)
    return kept


def add_to_scan(store: Store, rows: list[dict], now=None) -> int:
    """Write eligible rows onto the latest scan. Returns how many were upserted."""
    if not rows:
        return 0
    sid = store.ensure_scan(now, mode="fast")
    for r in rows:
        store.upsert_signal(sid, r)
    return len(rows)


def run_once(client, store: Store, env=None, log=print, now=None) -> dict:
    """One fast-lane pass. Caller counts client.calls against the daily guard."""
    env = env if env is not None else os.environ
    now = now or datetime.now(timezone.utc)
    if guard.exhausted(store.db, env):
        return {"skipped": "budget", "added": 0, "looked": 0, "calls": 0}
    n_pages = pages(env)
    before = getattr(client, "calls", 0)
    raw = fetch_new(client, n_pages=n_pages, now=now, log=log)
    kept = prepare(raw)
    added = add_to_scan(store, kept, now)
    used = getattr(client, "calls", 0) - before
    return {"added": added, "looked": len(raw), "eligible": len(kept), "calls": used, "pages": n_pages, "rows": kept}


def loop(db_path: str, stop, log=print) -> None:
    """Background loop used by the embedded watcher."""
    from .client import CoinGeckoOnchain
    wait = interval()
    log(f"[fast] loop started, every {wait}s, {pages()} new_pools page(s), ~{daily_calls()} calls/day")
    # first pass after a short delay so the full scan can take the first slot on boot
    if stop.wait(min(20.0, wait / 2)):
        return
    while not stop.is_set():
        t0 = __import__("time").time()
        store = Store(db_path)
        try:
            if guard.exhausted(store.db):
                pass
            else:
                with LOCK:
                    client = CoinGeckoOnchain()
                    out = run_once(client, store, log=log)
                if out.get("calls"):
                    guard.add(store.db, out["calls"])
                kept = out.get("rows") or []
                if kept:
                    try:
                        from . import callsbot
                        callsbot.announce_rows(store, kept, source="fast")
                    except Exception:
                        pass
                if out.get("added"):
                    log(f"[fast] added {out['added']} / {out['looked']} pools, {out['calls']} call(s)")
        except Exception as e:
            log(f"[fast] error {type(e).__name__}")
        finally:
            store.db.close()
        stop.wait(max(5.0, wait - (__import__("time").time() - t0)))
