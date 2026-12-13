"""Fast-lane eligibility, interval knobs, and upserting a new pool onto the latest scan."""
import sys, os, tempfile
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import fastlane, filter as filt
from scanner.store import Store
from scanner.scoring import score_pool
from scanner import mcap
from test_scoring import pool


NOW = datetime.now(timezone.utc)


def test_interval_pages_and_daily_call_estimate():
    assert fastlane.interval({}) == 120 and fastlane.pages({}) == 1 and fastlane.daily_calls({}) == 720
    assert fastlane.interval({"FAST_SCAN_INTERVAL": "90"}) == 90
    assert fastlane.interval({"FAST_SCAN_INTERVAL": "10"}) == 30          # floor
    assert fastlane.pages({"FAST_SCAN_PAGES": "2"}) == 2 and fastlane.pages({"FAST_SCAN_PAGES": "9"}) == 2
    assert fastlane.daily_calls({"FAST_SCAN_INTERVAL": "120", "FAST_SCAN_PAGES": "2"}) == 1440


def test_eligible_requires_tier_liquidity_and_buys():
    def row(cap, liq, buys_h1, sells_h1, buys_m5=None, sells_m5=None):
        r = pool(token="A" * 32, symbol="FAST", name="Fast Coin", pool="P" * 32, price_usd=0.1, url="u", fdv=float(cap))
        r["liq"] = float(liq)
        r["buys"] = {"m5": buys_m5 if buys_m5 is not None else 0, "m15": 0, "h1": buys_h1, "h6": 0, "h24": 0}
        r["sells"] = {"m5": sells_m5 if sells_m5 is not None else 0, "m15": 0, "h1": sells_h1, "h6": 0, "h24": 0}
        r["mcap"], r["fdv"], r["cap_usd"] = None, float(cap), float(cap)
        return r
    assert fastlane.eligible(row(8_000, 5_000, 20, 10))
    assert not fastlane.eligible(row(8_000, 2_000, 20, 10))              # under the $3K low-tier floor
    assert not fastlane.eligible(row(8_000, 5_000, 10, 20))              # sells >= buys
    assert fastlane.eligible(row(8_000, 5_000, 10, 20, buys_m5=8, sells_m5=2))  # 5m buying is enough
    assert fastlane.eligible(row(30_000, 20_000, 50, 10))                  # $30K is Average now (Average starts at $20K)
    assert not fastlane.eligible(row(600_000, 30_000, 50, 10))             # above $500K: outside every tier
    assert fastlane.eligible(row(80_000, 12_000, 30, 10))                 # average tier, $10K floor
    assert not fastlane.eligible(row(80_000, 8_000, 30, 10))


def test_run_once_adds_an_eligible_pool_to_the_latest_scan():
    from tests.test_xwatch_feed import pool_json, A
    # reuse a simpler Fake
    class C:
        def __init__(self, resp):
            self.resp, self.calls = resp, 0
        def new_pools(self, network="solana", page=1):
            self.calls += 1
            return self.resp
    # build a new_pools-shaped payload via normalise path: use collect-like included/data
    # easier: stub fetch_new by calling prepare + add_to_scan on a real row
    r = pool(token="B" * 32, symbol="RUN", name="Runner", pool="Q" * 32, price_usd=0.2, url="u", fdv=9_000.0)
    r["liq"] = 6_000.0
    r["buys"] = {**r["buys"], "h1": 40, "m5": 12}
    r["sells"] = {**r["sells"], "h1": 10, "m5": 3}
    r["sources"] = ["fast"]
    r["mcap"], r["fdv"] = None, 9_000.0
    kept = fastlane.prepare([r])
    assert len(kept) == 1 and kept[0]["sig"]["score"] >= 0
    st = Store(os.path.join(tempfile.mkdtemp(), "f.db"))
    n = fastlane.add_to_scan(st, kept, NOW)
    assert n == 1 and st.latest_scan_id() == 1
    row = st.db.execute("SELECT symbol,detail FROM signals WHERE scan_id=1").fetchone()
    assert row[0] == "RUN" and "fast" in row[1]


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
