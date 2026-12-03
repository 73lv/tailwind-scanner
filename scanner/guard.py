"""API credit guard + per-IP rate limiting for the public deployment.

* Budget: every CoinGecko call the web process makes (scan loop + cached chart candles) is added to a per-UTC-day counter in SQLite.
  When TAILWIND_DAILY_CALL_BUDGET is used up, scanning pauses until the next UTC day and the site says so.
* BudgetedClient: what public visitors' requests may use. It can ONLY fetch chart candles (cached 5 minutes per pool, counted), nothing else.
* RateLimiter: sliding-window limits per client IP; the server answers 429 with Retry-After."""
from __future__ import annotations
import os, time, threading
from collections import deque
from datetime import datetime, timezone

DEFAULT_BUDGET = 15000


def budget(env=None) -> int:
    env = os.environ if env is None else env
    try:
        return max(0, int(env.get("TAILWIND_DAILY_CALL_BUDGET") or DEFAULT_BUDGET))
    except ValueError:
        return DEFAULT_BUDGET


def min_interval(env=None) -> int:
    """Seconds between scans: TAILWIND_SCAN_INTERVAL, never below 300 (5 minutes) or TAILWIND_MIN_INTERVAL."""
    env = os.environ if env is None else env
    def i(k, d):
        try:
            return int(env.get(k) or d)
        except ValueError:
            return d
    return max(300, i("TAILWIND_MIN_INTERVAL", 300), i("TAILWIND_SCAN_INTERVAL", 300))


def _day(now=None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")


def ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS api_budget(day TEXT PRIMARY KEY, calls INTEGER DEFAULT 0)")


def used(db, now=None) -> int:
    ensure(db)
    r = db.execute("SELECT calls FROM api_budget WHERE day=?", (_day(now),)).fetchone()
    return r[0] if r else 0


def add(db, n: int, now=None) -> int:
    ensure(db)
    db.execute("INSERT INTO api_budget(day,calls) VALUES(?,?) ON CONFLICT(day) DO UPDATE SET calls=calls+excluded.calls", (_day(now), int(n)))
    db.commit()
    return used(db, now)


def exhausted(db, env=None, now=None) -> bool:
    b = budget(env)
    return b > 0 and used(db, now) >= b


def status(db, env=None) -> dict:
    return {"used": used(db), "budget": budget(env), "exhausted": exhausted(db, env), "day": _day()}


class BudgetedClient:
    """Wraps the real CoinGecko client for visitor-triggered work: only pool_ohlcv, 5-minute cache, counted against the daily budget."""
    TTL = 300.0

    def __init__(self, inner, db_path: str):
        self.inner, self.db_path, self.mode = inner, db_path, getattr(inner, "mode", "")
        self._cache: dict = {}
        self._lock = threading.Lock()

    def pool_ohlcv(self, pool, timeframe="minute", aggregate=5, limit=72):
        key = (pool, timeframe, aggregate, limit)
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.time() - hit[0] < self.TTL:
                return hit[1]
        from .store import Store
        db = Store(self.db_path).db
        try:
            if exhausted(db):
                return None
            resp = self.inner.pool_ohlcv(pool, timeframe, aggregate, limit)
            add(db, 1)
        finally:
            db.close()
        with self._lock:
            if len(self._cache) > 400:
                self._cache.clear()
            self._cache[key] = (time.time(), resp)
        return resp

    def __getattr__(self, name):                     # everything else is refused for visitors
        raise AttributeError(f"{name} is not available in public mode")


class RateLimiter:
    """allow(ip, bucket, limit, window_s) -> (ok, retry_after_s). In-memory sliding window; stale IPs are dropped."""

    def __init__(self):
        self.hits: dict = {}
        self.lock = threading.Lock()
        self.last_gc = time.time()

    def allow(self, ip: str, bucket: str, limit: int, window: float, now: float | None = None) -> tuple[bool, int]:
        now = time.time() if now is None else now
        with self.lock:
            if now - self.last_gc > 300:
                for k in [k for k, q in self.hits.items() if not q or now - q[-1] > 3600]:
                    del self.hits[k]
                self.last_gc = now
            q = self.hits.setdefault((ip, bucket), deque())
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False, max(1, int(window - (now - q[0])))
            q.append(now)
            return True, 0
