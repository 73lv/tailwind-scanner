#!/usr/bin/env python3
"""Export the auto track record from the box's own scan history to seed/track_seed.json (loaded on a fresh database).
Every Watch / Strong alert in data/tailwind.db opens a call at its alert price; later scans mark it; coins that left the scans are
resolved from CoinGecko 5-minute price history (needs COINGECKO_API_KEY). Public token data only.   python3 scripts/export_track_seed.py"""
import json, os, sqlite3, sys, time
from datetime import datetime, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from scanner import track
from scanner.client import CoinGeckoOnchain, load_dotenv

load_dotenv(os.path.join(ROOT, ".env"))
db = sqlite3.connect(os.path.join(ROOT, "data", "tailwind.db"))
tr = track.replay(db)
now = datetime.now(timezone.utc)
need = [c for c in tr._q(order="id", limit=100000) if c["exit_kind"] in ("lost", None)]
pools = dict(db.execute("SELECT token, pool FROM signals WHERE pool IS NOT NULL GROUP BY token").fetchall())
client, candles = CoinGeckoOnchain(), {}
for c in need:
    pool = pools.get(c["token"])
    if not pool:
        continue
    end = min(now.timestamp(), track._dt(c["opened_at"]).timestamp() + track.HOLD_H * 3600 + 600)
    try:
        resp = client.pool_ohlcv_range(pool, end, limit=1000, aggregate=5)
        lst = (((resp or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        candles[c["token"]] = [(x[0], x[4]) for x in lst]
    except Exception as e:
        print("candles failed", c["symbol"], type(e).__name__)
print("refine:", track.refine_with_candles(tr, candles, now))
out = tr.export()
os.makedirs(os.path.join(ROOT, "seed"), exist_ok=True)
json.dump(out, open(os.path.join(ROOT, "seed", "track_seed.json"), "w"), indent=1)
s = tr.summary()
print(f"seed: {len(out['calls'])} calls, {s['closed']} closed, {s['open']} open, win rate {s['win_rate']}%, avg {s['avg_return']}%")
