"""Narratives = the broad themes of scanner/themes.py: every coin sits in exactly ONE theme, and theme-level stats
(score, rank, velocity, siblings) are computed here. 'Other / Unthemed' is kept as a bucket but is not a narrative."""
from __future__ import annotations
from collections import defaultdict
from .themes import assign, OTHER, ALL_THEMES


def detect(rows: list[dict]) -> dict[str, list[dict]]:
    """{theme: [rows]} - one theme per coin (classified from name/symbol and CoinGecko categories)."""
    if any("theme" not in r for r in rows):
        assign(rows)
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[r["theme"]].append(r)
    return dict(groups)


def score_narratives(groups: dict[str, list[dict]], prev: dict | None = None, min_members: int = 1):
    out = []
    total_h1 = sum(r["vol"]["h1"] for rs in groups.values() for r in rs) or 1
    for name, rows in groups.items():
        if len(rows) < min_members:
            continue
        rows = sorted(rows, key=lambda r: r["sig"]["score"], reverse=True)
        top3 = [r["sig"]["score"] for r in rows[:3]]
        quality = sum(top3) / len(top3)
        breadth = min(len(rows), 6) / 6
        vol_h1 = sum(r["vol"]["h1"] for r in rows)
        vol_m15_rate = sum(r["vol"]["m15"] for r in rows) * 4
        accel = vol_m15_rate / max(vol_h1, 1)
        early_share = sum(1 for r in rows if r["sig"]["stage"] in ("EARLY", "BUILDING")) / len(rows)
        score = 0.5 * quality + 25 * breadth + 15 * min(accel / 2, 1) + 10 * early_share
        delta = None
        if prev and name in prev:
            p = prev[name]
            delta = {"members": len(rows) - p["members"],
                     "vol_h1_pct": round(100 * (vol_h1 - p["vol_h1"]) / max(p["vol_h1"], 1), 1)}
        out.append({"narrative": name, "unthemed": name == OTHER, "score": round(min(score, 100), 1), "members": len(rows),
                    "vol_h1": vol_h1, "vol_accel": round(accel, 2), "early_share": round(early_share, 2),
                    "share_of_volume": round(100 * vol_h1 / total_h1, 1), "delta_vs_last_scan": delta,
                    "top": [(r["symbol"], r["sig"]["score"], r["sig"]["stage"]) for r in rows[:5]],
                    "tokens": [{"token": r["token"], "symbol": r["symbol"], "score": r["sig"]["score"],
                                "stage": r["sig"]["stage"]} for r in rows[:12]]})
    out.sort(key=lambda n: n["score"], reverse=True)
    return out
