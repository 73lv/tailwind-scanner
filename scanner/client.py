"""Minimal CoinGecko onchain (GeckoTerminal) client. Stdlib only.

Source order:
  1. CoinGecko API  (pro-api.coingecko.com with COINGECKO_PLAN=pro, else api.coingecko.com
     with a Demo key, else keyless api.coingecko.com)
  2. If CoinGecko answers 401/403 for a keyless call, fall back to the public
     GeckoTerminal API (api.geckoterminal.com, operated by CoinGecko) so the scanner still runs.
Every call records which source served it so output can be honest about provenance.
"""
from __future__ import annotations
import json, os, time, urllib.request, urllib.error, urllib.parse

UA = "tailwind/0.1 (hackathon project; Data by Coingecko API)"


def load_dotenv(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class CoinGeckoOnchain:
    def __init__(self, api_key: str | None = None, plan: str | None = None, verbose: bool = False):
        self.key = api_key if api_key is not None else os.environ.get("COINGECKO_API_KEY", "").strip()
        self.plan = (plan or os.environ.get("COINGECKO_PLAN", "auto")).lower()
        self.verbose = verbose
        if self.key and self.plan == "auto":      # probe: pro key on pro host, else demo key on demo host
            self.plan = "pro" if self._probe_pro() else "demo"
        if self.key and self.plan == "pro":
            self.base = "https://pro-api.coingecko.com/api/v3/onchain"
            self.headers = {"x-cg-pro-api-key": self.key}
            self.min_gap = 0.15          # Analyst plan: 500 rpm
            self.mode = "coingecko-pro"
        elif self.key:
            self.base = "https://api.coingecko.com/api/v3/onchain"
            self.headers = {"x-cg-demo-api-key": self.key}
            self.min_gap = 0.7           # Demo: 100 rpm (shared with other calls)
            self.mode = "coingecko-demo"
        else:
            self.base = "https://api.coingecko.com/api/v3/onchain"
            self.headers = {}
            self.min_gap = 2.2           # keyless: shared IP limit, be gentle
            self.mode = "coingecko-keyless"
        self.fallback = "https://api.geckoterminal.com/api/v2"
        self._last = 0.0
        self.calls = 0
        self.sources_used: dict[str, int] = {}

    def _probe_pro(self) -> bool:
        req = urllib.request.Request("https://pro-api.coingecko.com/api/v3/key",
                                     headers={"x-cg-pro-api-key": self.key, "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status == 200
        except Exception:
            return False

    def key_usage(self):
        """Plan / credit usage (never includes the key itself)."""
        if self.mode != "coingecko-pro":
            return None
        status, d = self._http("https://pro-api.coingecko.com/api/v3/key", self.headers)
        if status != 200 or not d:
            return None
        return {k: d.get(k) for k in ("plan", "rate_limit_request_per_minute", "monthly_call_credit",
                                      "current_total_monthly_calls", "current_remaining_monthly_calls")}

    def _wait(self):
        gap = time.time() - self._last
        if gap < self.min_gap:
            time.sleep(self.min_gap - gap)
        self._last = time.time()

    def _http(self, url: str, headers: dict, retries: int = 3):
        for attempt in range(retries):
            self._wait()
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": UA, **headers})
            try:
                with urllib.request.urlopen(req, timeout=25) as r:
                    self.calls += 1
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    time.sleep(5 * (attempt + 1))
                    continue
                if e.code >= 500:
                    time.sleep(2 * (attempt + 1))
                    continue
                return e.code, None
            except (urllib.error.URLError, TimeoutError):
                time.sleep(2 * (attempt + 1))
        return 0, None

    def get(self, path: str, **params):
        """GET /onchain/<path>. Returns parsed JSON or None."""
        qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        suffix = f"{path}?{qs}" if qs else path
        status, data = self._http(f"{self.base}/{suffix}", self.headers)
        if status == 200:
            self.sources_used[self.mode] = self.sources_used.get(self.mode, 0) + 1
            return data
        if status in (401, 403) and not self.key:
            status, data = self._http(f"{self.fallback}/{suffix}", {})
            if status == 200:
                self.sources_used["geckoterminal-public"] = self.sources_used.get("geckoterminal-public", 0) + 1
                return data
        if self.verbose:
            print(f"  ! {path} -> HTTP {status}")
        return None

    # ---- endpoint helpers -------------------------------------------------
    def trending_pools(self, network="solana", duration="1h", page=1):
        return self.get(f"networks/{network}/trending_pools", duration=duration, page=page, include="base_token")

    def new_pools(self, network="solana", page=1):
        return self.get(f"networks/{network}/new_pools", page=page, include="base_token")

    def top_pools(self, network="solana", page=1, sort="h24_volume_usd_desc"):
        return self.get(f"networks/{network}/pools", page=page, sort=sort, include="base_token")

    def token_pools(self, address, network="solana", page=1):
        """Pools that trade one token (with the token info included), for the X-search discovery lookup."""
        return self.get(f"networks/{network}/tokens/{address}/pools", page=page, include="base_token")

    def token_info(self, address, network="solana"):          # key required
        return self.get(f"networks/{network}/tokens/{address}/info")

    def pool_ohlcv(self, pool, timeframe="minute", aggregate=5, limit=48, network="solana"):  # key required
        return self.get(f"networks/{network}/pools/{pool}/ohlcv/{timeframe}", aggregate=aggregate, limit=limit)

    def token_prices(self, addresses, network="solana"):
        """USD prices for up to 30 token addresses: {address: float}. Missing tokens are omitted."""
        out = {}
        addrs = list(dict.fromkeys(a for a in addresses if a))
        for i in range(0, len(addrs), 30):
            resp = self.get(f"simple/networks/{network}/token_price/{','.join(addrs[i:i + 30])}")
            prices = (((resp or {}).get("data") or {}).get("attributes") or {}).get("token_prices") or {}
            for a, v in prices.items():
                try:
                    if v is not None and float(v) > 0:
                        out[a] = float(v)
                except (TypeError, ValueError):
                    pass
        return out

    def pool_ohlcv_range(self, pool, before_ts, limit=1000, aggregate=1, network="solana"):  # Analyst: minute history
        return self.get(f"networks/{network}/pools/{pool}/ohlcv/minute", aggregate=aggregate,
                        before_timestamp=int(before_ts), limit=limit, currency="usd", token="base")

    def top_holders(self, address, network="solana", holders=20):  # Analyst+
        return self.get(f"networks/{network}/tokens/{address}/top_holders", holders=holders)

    def categories(self, page=1):                               # Analyst+
        return self.get("categories", page=page)

    def category_pools(self, category_id, page=1):             # Analyst+
        return self.get(f"categories/{category_id}/pools", page=page, include="base_token")
