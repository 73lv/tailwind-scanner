"""The scan loop inside the web process (TAILWIND_EMBEDDED_WATCHER=1): one free web service does everything.
Respects the credit guard: interval >= 5 minutes, and scanning pauses for the rest of the UTC day once TAILWIND_DAILY_CALL_BUDGET is used."""
from __future__ import annotations
import os, sys, threading, time, traceback
from datetime import datetime, timezone
from . import guard
from .store import Store
from . import fastlane

STATE: dict = {"running": False, "last_scan": None, "paused_budget": False, "errors": 0, "scans": 0}


def _args():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    import scan                                                  # the CLI module: build_parser() gives the default arguments
    return scan, scan.build_parser().parse_args([])


def loop(db_path: str, stop: threading.Event, log=print) -> None:
    scan, args = _args()
    args.db = db_path
    store = Store(db_path)
    interval = guard.min_interval()
    STATE["running"] = True
    log(f"[embedded] scan loop started, every {interval}s, daily call budget {guard.budget()}")
    try:
        while not stop.is_set():
            t0 = time.time()
            if guard.exhausted(store.db):
                if not STATE["paused_budget"]:
                    log("[embedded] daily API call budget used up: scanning paused until the next UTC day")
                STATE["paused_budget"] = True
            else:
                STATE["paused_budget"] = False
                try:
                    with fastlane.LOCK:
                        out = scan.run(args, store, quiet=True)
                    used = guard.add(store.db, out.get("api_calls") or 0)
                    STATE.update(last_scan=datetime.now(timezone.utc).isoformat(), scans=STATE["scans"] + 1)
                    log(f"[embedded] scan#{out['scan_id']} coins={out['cap']['coins']} low-cap picks={out['cap']['picks']} calls={out['api_calls']} today={used}/{guard.budget()}")
                except Exception as e:                           # never die on a transient error
                    STATE["errors"] += 1
                    log(f"[embedded] scan error {type(e).__name__}")
                    traceback.print_exc(limit=2)
            stop.wait(max(5.0, t0 + interval - time.time()))
    finally:
        STATE["running"] = False


def start(db_path: str, log=print) -> threading.Event:
    stop = threading.Event()
    threading.Thread(target=loop, args=(db_path, stop, log), daemon=True, name="scan-loop").start()
    threading.Thread(target=fastlane.loop, args=(db_path, stop, log), daemon=True, name="fast-loop").start()
    return stop
