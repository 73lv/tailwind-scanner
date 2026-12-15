#!/usr/bin/env python3
"""Push every call from the alpha-calls bot (Trade) to Tailwind's POST /api/alpha/ingest.

    python3 tools/push_alpha_calls.py --url http://127.0.0.1:8787          # local
    python3 tools/push_alpha_calls.py --url https://tailwind-scanner.onrender.com

Never queries Trade's live SQLite: it takes a quick read-only backup into a temp file (2 s lock timeout, source closed at once) and
reads only the copy. Always sends the full history (the free host wipes
its DB on each deploy); the server upserts by (mint, called_at), so re-running is idempotent. The token is read from a file and never printed.
"""
from __future__ import annotations
import argparse, json, os, shutil, sqlite3, sys, tempfile, time, urllib.request, urllib.error

DB = "/workspace/gmgn-bot/data/alphabot.sqlite"
XRES = "/workspace/gmgn-bot/data/x_results.json"
TOKEN_FILE = "/workspace/tailwind-secrets/xwatch_ingest_token"


def open_ro(path: str):
    """Snapshot the live DB into a temp file and return a connection to the COPY. The live file is opened read-only with a short timeout
    and closed right after the backup, so no long-lived connection or transaction ever sits on it."""
    tmp = tempfile.mkdtemp(prefix="alphasnap-")
    dst = os.path.join(tmp, "a.sqlite")
    last = None
    for _ in range(5):
        src = d = None
        try:
            src = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
            d = sqlite3.connect(dst)
            src.backup(d)
            d.close(); d = None
            src.close(); src = None
            db = sqlite3.connect(dst)
            db.execute("SELECT COUNT(*) FROM calls").fetchone()
            return db, tmp
        except sqlite3.OperationalError as e:
            last = e
        finally:
            if d is not None:
                d.close()
            if src is not None:
                src.close()
        time.sleep(2)
    shutil.rmtree(tmp, ignore_errors=True)
    raise SystemExit(f"could not snapshot the alpha-calls DB (busy): {last}")


def xstories(path: str) -> dict:
    try:
        res = (json.load(open(path)) or {}).get("results") or {}
    except Exception:
        return {}
    out = {}
    for mint, v in (res.items() if isinstance(res, dict) else []):
        o = ((v or {}).get("raw") or {}).get("origin") or {}
        if o.get("url"):
            out[mint] = {"x_handle": o.get("handle"), "x_url": o.get("url"), "x_text": o.get("text")}
    return out


def build(db, xr: dict) -> list:
    db.row_factory = sqlite3.Row
    out = []
    for r in db.execute("SELECT * FROM calls ORDER BY called_at"):
        c = {k: r[k] for k in ("mint", "symbol", "name", "tier", "score", "called_at", "cur_mc", "cur_mult", "peak_mc",
                               "peak_5m", "peak_15m", "peak_1h", "peak_6h", "peak_24h", "rug", "last_check", "twitter")}
        c["entry_mc"] = r["mc_entry"]
        story = {}
        try:
            lo = json.loads(r["lore"] or "null") or {}
            if lo.get("url"):
                story = {"x_handle": lo.get("handle"), "x_url": lo.get("url"), "x_text": lo.get("text")}
        except Exception:
            pass
        c.update(story or xr.get(r["mint"]) or {})
        out.append(c)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8787")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--x-results", default=XRES)
    ap.add_argument("--token-file", default=TOKEN_FILE)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    db, tmp = open_ro(a.db)
    try:
        calls = build(db, xstories(a.x_results))
    finally:
        db.close()
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"{len(calls)} calls read (from a snapshot copy)")
    if a.dry_run:
        return 0
    token = open(a.token_file).read().strip()
    tot = {"new": 0, "updated": 0, "rejected": 0}
    for i in range(0, len(calls), 200):
        req = urllib.request.Request(a.url.rstrip("/") + "/api/alpha/ingest", data=json.dumps({"calls": calls[i:i + 200]}).encode(),
                                     headers={"Content-Type": "application/json", "X-Ingest-Token": token}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                o = json.load(resp)
        except urllib.error.HTTPError as e:
            print(f"HTTP {e.code}: {e.read()[:200].decode(errors='replace')}")
            return 1
        for k in tot:
            tot[k] += o.get(k, 0)
    print(f"pushed: {tot}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
