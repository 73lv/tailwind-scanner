"""Jupiter helpers: a swap deep link and a read-only quote for expected price impact. Tailwind never signs
or sends a transaction; quotes are informational for paper trades only."""
from __future__ import annotations
import json, urllib.parse, urllib.request

SOL_MINT = "So11111111111111111111111111111111111111112"
QUOTE_URL = "https://lite-api.jup.ag/swap/v1/quote"


def swap_link(mint: str) -> str:
    return f"https://jup.ag/swap/SOL-{urllib.parse.quote(mint)}"


def quote(mint: str, size_sol: float, slippage_bps: int = 100, timeout=12) -> dict:
    """Quote SOL -> token for size_sol. Returns {ok, price_impact_pct, route, out_amount, usd_value} or {ok: False, error}."""
    if size_sol <= 0:
        return {"ok": False, "error": "size must be > 0"}
    q = urllib.parse.urlencode({"inputMint": SOL_MINT, "outputMint": mint, "amount": int(size_sol * 1e9),
                                "slippageBps": slippage_bps})
    try:
        req = urllib.request.Request(f"{QUOTE_URL}?{q}", headers={"Accept": "application/json", "User-Agent": "tailwind/0.1"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
    except Exception as e:
        return {"ok": False, "error": f"quote unavailable ({type(e).__name__})"}
    if "outAmount" not in d:
        return {"ok": False, "error": str(d.get("error") or "no route")[:120]}
    return {"ok": True, "price_impact_pct": round(float(d.get("priceImpactPct") or 0) * 100, 3),
            "route": " → ".join(x["swapInfo"].get("label", "?") for x in d.get("routePlan", [])),
            "out_amount_raw": d["outAmount"], "min_out_raw": d.get("otherAmountThreshold"),
            "usd_value": float(d["swapUsdValue"]) if d.get("swapUsdValue") else None, "slippage_bps": slippage_bps}
