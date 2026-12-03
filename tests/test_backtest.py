import sys, os, tempfile, sqlite3
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from scanner.store import Store
from scanner import backtest as bt

T0 = 1_800_000_000          # fixed synthetic epoch


def setup(d, prices_by_minute, scores=(35, 55), pool="P1"):
    st = Store(os.path.join(d, "t.db"))
    db = st.db
    for i, sc in enumerate(scores):
        ts = datetime.fromtimestamp(T0 + i * 300, timezone.utc).isoformat()
        sid = db.execute("INSERT INTO scans(ts,mode,tokens,api_calls) VALUES(?,?,?,?)", (ts, "t", 1, 1)).lastrowid
        db.execute("INSERT INTO signals(scan_id,token,pool,symbol,name,score,stage,liq,vol_m15,vol_h1,vol_h24,chg_h1,age_h,price,flags) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (sid, "TOK", pool, "TK", "Tk", sc, "BUILDING", 1e5, 0, 0, 0, 0, 1, 1.0, ""))
    db.executescript(bt.SCHEMA)
    for m, (h, l, c) in prices_by_minute.items():
        db.execute("INSERT INTO candles VALUES(?,?,?,?,?,?,?)", (pool, T0 + m * 60, c, h, l, c, 100))
    db.commit()
    return db


def test_first_crossing_and_forward_returns():
    with tempfile.TemporaryDirectory() as d:
        candles = {m: (1.0, 1.0, 1.0) for m in range(0, 6)}
        candles.update({6: (1.0, 0.8, 0.8), 10: (1.2, 1.1, 1.2), 20: (1.6, 1.4, 1.5), 60: (2.0, 1.9, 2.0), 70: (9.0, 8.0, 9.0)})
        db = setup(d, candles)
        evs = bt.events(db)
        e50 = [e for e in evs if e["threshold"] == 50][0]
        assert e50["t"] == T0 + 300 and [e for e in evs if e["threshold"] == 0][0]["t"] == T0   # crosses 50 on 2nd scan
        f = bt.forward(db, e50, now=T0 + 300 + 2 * 3600)
        assert round(f["15m"]["ret"], 6) == 50.0 and round(f["15m"]["dd"], 6) == -20.0          # exit 1.5 at +15m, low close 0.8
        assert round(f["1h"]["ret"], 6) == 100.0 and f["4h"] is None                            # 4h window not elapsed -> None


def test_rug_candle_booked_as_minus_100():
    with tempfile.TemporaryDirectory() as d:
        candles = {0: (1, 1, 1), 5: (1, 1, 1), 8: (50.0, 0.001, 40.0)}
        db = setup(d, candles)
        e = [e for e in bt.events(db) if e["threshold"] == 50][0]
        f = bt.forward(db, e, now=T0 + 10 * 3600)
        assert f["15m"]["ret"] == -100.0 and f["15m"]["liquidity_event"] is True


def test_run_reports_counts_and_small_sample_without_api():
    with tempfile.TemporaryDirectory() as d:
        db = setup(d, {0: (1, 1, 1), 5: (1, 1, 1), 20: (1.1, 1.1, 1.1)})
        res = bt.run(db, client=None, now=T0 + 10 * 3600)
        assert res["events"]["50"] == 1 and res["events"]["60"] == 0 and res["ohlcv_calls"] == 0
        row = [r for r in res["table"] if r["threshold"] == 50 and r["stage"] == "ALL" and r["horizon"] == "15m"][0]
        assert row["n"] == 1 and row["small_sample"] is True and row["hit_rate_net"] == 100.0
        assert bt.latest(db)["events"]["50"] == 1 and "Data by Coingecko API" == res["attribution"]
        assert "small sample" in bt.format_table(res)


def test_empty_history():
    with tempfile.TemporaryDirectory() as d:
        db = Store(os.path.join(d, "e.db")).db
        res = bt.run(db, client=None)
        assert res["table"] == [] and res["measured_windows"] == 0 and "No completed" in bt.format_table(res)


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
