"""Low-tier post-mortem gates: sellers in control (5m / 15m buy share) and already dumped (price vs high seen)."""
import sys, os, json, tempfile
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import filter as filt
from scanner.store import Store
from scanner.scoring import score_pool
from scanner.dashboard_data import overview
from test_scoring import pool

KEYS = ("LOW_SELLERS_GATE", "LOW_DUMPED_GATE", "LOW_SELLERS_M5_MAX", "LOW_SELLERS_M15_MAX", "LOW_SELLERS_MIN_TXNS", "LOW_DUMPED_MAX_OF_HIGH")


class env:
    def __init__(self, **kw):
        self.kw = kw
    def __enter__(self):
        self.old = {k: os.environ.get(k) for k in KEYS}
        for k in KEYS:
            os.environ.pop(k, None)
        os.environ.update({k: str(v) for k, v in self.kw.items()})
    def __exit__(self, *a):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def low(**kw):
    c = {"cap_usd": 8_000, "liq": 6_000, "narr_strength": "STRONG", "buys": {"m5": 30, "m15": 80}, "sells": {"m5": 20, "m15": 60},
         "price_usd": 1.0, "high_seen": 1.2}
    c.update(kw)
    return c


def reasons(c):
    return filt.classify(c)["junk_reasons"]


def test_sellers_gate_m5():
    with env():
        assert filt.REASON_SELLERS in reasons(low(buys={"m5": 4, "m15": 80}, sells={"m5": 8, "m15": 60}))      # 5m share 0.33 < 0.50
        assert filt.REASON_SELLERS not in reasons(low(buys={"m5": 11, "m15": 30}, sells={"m5": 9, "m15": 70}))   # 5m 0.55 ok; 15m is not used when 5m exists
        assert filt.REASON_SELLERS not in reasons(low())


def test_sellers_ignores_thin_or_missing_windows():
    with env():
        assert filt.REASON_SELLERS not in reasons(low(buys={"m5": 0, "m15": 0}, sells={"m5": 2, "m15": 3}))    # under 5 trades: noise
        c = low(); c.pop("buys"); c.pop("sells")
        assert filt.REASON_SELLERS not in reasons(c)                                                          # nothing stored: not junk
        c["metrics"] = {"buy_ratio_15m": 0.30}                                                                 # older rows: stored 15m ratio is the fallback
        assert filt.REASON_SELLERS in reasons(c)
        c["metrics"] = {"buy_ratio_15m": 0.5}
        assert filt.REASON_SELLERS not in reasons(c)


def test_dashboard_row_flat_fields():
    with env():
        c = {"cap_usd": 8_000, "liq": 6_000, "narr_strength": "STRONG", "buys_m5": 3, "sells_m5": 9, "price": 1.0}
        assert filt.REASON_SELLERS in reasons(c)


def test_dumped_gate():
    with env():
        assert filt.REASON_DUMPED in reasons(low(price_usd=0.5, high_seen=1.0))
        assert filt.REASON_DUMPED in reasons(low(price_usd=0.4, high_seen=1.0))
        assert filt.REASON_DUMPED not in reasons(low(price_usd=0.51, high_seen=1.0))
        assert filt.REASON_DUMPED not in reasons(low(price_usd=0.4, high_seen=None))                           # no history: not junk
        assert filt.REASON_DUMPED in reasons({"cap_usd": 8_000, "narr_strength": "STRONG", "price": 0.3, "high_seen": 1.0})


def test_low_tier_only():
    with env():
        for cap in (60_000, 300_000):
            c = low(cap_usd=cap, buys={"m5": 1, "m15": 5}, sells={"m5": 20, "m15": 60}, price_usd=0.2, high_seen=1.0)
            rs = reasons(c)
            assert filt.REASON_SELLERS not in rs and filt.REASON_DUMPED not in rs


def test_env_modes_and_thresholds():
    bad = low(buys={"m5": 2, "m15": 80}, sells={"m5": 10, "m15": 60}, price_usd=0.3, high_seen=1.0)
    with env(LOW_SELLERS_GATE="off", LOW_DUMPED_GATE="0"):
        rs = reasons(bad)
        assert filt.REASON_SELLERS not in rs and filt.REASON_DUMPED not in rs
    with env(LOW_SELLERS_GATE="flag", LOW_DUMPED_GATE="flag"):
        out = filt.classify(bad)
        assert filt.REASON_SELLERS not in out["junk_reasons"] and filt.REASON_DUMPED not in out["junk_reasons"]
        assert out["low_flags"] == [filt.REASON_SELLERS, filt.REASON_DUMPED]
        c = dict(bad); filt.apply(c)
        assert c["low_flags"] == [filt.REASON_SELLERS, filt.REASON_DUMPED] and c["junk"] is False
    with env(LOW_SELLERS_M5_MAX="0.1", LOW_DUMPED_MAX_OF_HIGH="0.2"):
        rs = reasons(bad)
        assert filt.REASON_SELLERS not in rs and filt.REASON_DUMPED not in rs
    with env(LOW_SELLERS_MIN_TXNS="20"):
        assert filt.REASON_SELLERS not in reasons(low(buys={"m5": 2, "m15": 80}, sells={"m5": 10, "m15": 60}))


def test_store_records_windows_and_high_seen_and_overview_gates():
    with env(), tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        now = datetime.now(timezone.utc)
        tok = "L" * 32
        for i, price in enumerate((1.0, 0.9, 0.45)):
            r = pool(token=tok, symbol="LOWX", name="Low X", pool="Q" * 32, price_usd=price, url="u", fdv=8_000.0, mcap=None, liq=6_000.0)
            r["sig"] = score_pool(r)
            st.save_scan(now - timedelta(minutes=20 - 10 * i), "coingecko-pro", [r], [], [], 1)
        assert r["high_seen"] == 1.0
        det = json.loads(st.db.execute("SELECT detail FROM signals WHERE token=? ORDER BY scan_id DESC LIMIT 1", (tok,)).fetchone()[0])
        assert det["buys_m5"] == 40 and det["sells_m5"] == 20 and det["buys_m15"] == 150 and det["high_seen"] == 1.0
        o = overview(st, d, show_all=True)
        row = [s for s in o["signals"] if s["token"] == tok][0]
        assert row["high_seen"] == 1.0 and row["buys_m5"] == 40
        assert filt.REASON_DUMPED in row["junk_reasons"] and row["junk"] is True
        # fast-lane upsert path records the same fields
        r2 = pool(token="M" * 32, symbol="FASTX", name="Fast X", pool="R" * 32, price_usd=0.2, url="u", fdv=8_000.0, liq=6_000.0)
        r2["sig"] = score_pool(r2)
        st.upsert_signal(st.db.execute("SELECT MAX(id) FROM scans").fetchone()[0], r2)
        assert r2["high_seen"] == 0.2


def test_overview_backfills_high_seen_for_old_rows():
    with env(), tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        now = datetime.now(timezone.utc)
        tok = "O" * 32
        for i, price in enumerate((2.0, 0.8)):
            r = pool(token=tok, symbol="OLDX", name="Old X", pool="S" * 32, price_usd=price, url="u", fdv=8_000.0, liq=6_000.0)
            r["sig"] = score_pool(r)
            st.save_scan(now - timedelta(minutes=10 - 10 * i), "coingecko-pro", [r], [], [], 1)
        for sid, det in st.db.execute("SELECT scan_id, detail FROM signals").fetchall():   # simulate rows saved before this change
            dd = json.loads(det)
            for k in ("high_seen", "buys_m5", "sells_m5", "buys_m15", "sells_m15"):
                dd.pop(k, None)
            st.db.execute("UPDATE signals SET detail=? WHERE scan_id=?", (json.dumps(dd), sid))
        st.db.commit()
        row = [s for s in overview(st, d, show_all=True)["signals"] if s["token"] == tok][0]
        assert row["high_seen"] == 2.0 and filt.REASON_DUMPED in row["junk_reasons"]


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
