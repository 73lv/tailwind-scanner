"""CoinGecko onchain category momentum (Analyst+). Categories span all networks; we rank by recent
volume change among categories with meaningful 24h volume and use the leaders to discover Solana pools."""
from __future__ import annotations
from .enrich import GENERIC_CATEGORIES


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def fetch_categories(client, min_h24_volume=1_000_000, pages=1) -> list[dict]:
    out = []
    for pg in range(1, pages + 1):
        resp = client.categories(pg)
        if not resp:
            break
        for c in resp.get("data", []):
            a = c["attributes"]
            v = a.get("volume_change_percentage") or {}
            out.append({"id": c["id"], "name": a.get("name"), "vol_chg_h1": _f(v.get("h1")), "vol_chg_h6": _f(v.get("h6")),
                        "h24_volume": _f(a.get("h24_volume_usd")), "h24_tx": int(a.get("h24_tx_count") or 0)})
    out = [c for c in out if c["h24_volume"] >= min_h24_volume]
    out.sort(key=lambda c: c["vol_chg_h1"], reverse=True)
    return out


def discovery_ids(cats: list[dict], n=3) -> list[str]:
    """Top categories by 1h volume change with positive 1h and 6h momentum (skip generic launchpad buckets)."""
    picks = [c["id"] for c in cats if c["id"] not in GENERIC_CATEGORIES and c["vol_chg_h1"] > 0 and c["vol_chg_h6"] > 0]
    return picks[:n]
