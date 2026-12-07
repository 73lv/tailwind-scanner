"""Collect candidate Solana pools from CoinGecko onchain endpoints and normalise them."""
from __future__ import annotations
from datetime import datetime, timezone

STABLES_MAJORS = {"SOL", "WSOL", "USDC", "USDT", "USDS", "PYUSD", "JITOSOL", "MSOL", "BSOL", "JUPSOL",
                  "WBTC", "CBBTC", "WETH", "ETH", "BTC", "JUP", "RAY", "JTO", "PYTH", "USD1", "USDE"}


def f(x, default=0.0):
    try:
        return float(x) if x is not None else default
    except (TypeError, ValueError):
        return default


def parse_time(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def _img(u):
    """Token logo URL from the API (https only, so the page never loads a plain-http or odd-scheme image)."""
    return u if isinstance(u, str) and u.startswith("https://") and len(u) < 300 else None


def normalise(pool: dict, tokens: dict, source: str, now: datetime) -> dict | None:
    a = pool["attributes"]
    rel = pool.get("relationships", {}).get("base_token", {}).get("data", {}) or {}
    tok = tokens.get(rel.get("id"), {})
    sym = (tok.get("symbol") or a["name"].split(" / ")[0]).strip()
    name = (tok.get("name") or "").strip()
    if sym.upper() in STABLES_MAJORS:
        return None
    created = parse_time(a.get("pool_created_at") or "")
    age_h = max((now - created).total_seconds() / 3600, 0.01) if created else 9999.0
    tx, vol, pc = a.get("transactions", {}), a.get("volume_usd", {}), a.get("price_change_percentage", {})

    def t(w, k):
        return int(tx.get(w, {}).get(k, 0) or 0)

    return {
        "pool": a["address"], "pair": a["name"], "symbol": sym, "name": name,
        "token": tok.get("address") or rel.get("id", "").replace("solana_", ""),
        "age_h": age_h, "created": a.get("pool_created_at"),
        "dex_id": ((pool.get("relationships") or {}).get("dex") or {}).get("data", {}).get("id"),
        "price_usd": f(a.get("base_token_price_usd")),
        "fdv": f(a.get("fdv_usd"), None) if a.get("fdv_usd") else None,
        "mcap": f(a.get("market_cap_usd"), None) if a.get("market_cap_usd") else None,     # GeckoTerminal market_cap_usd (usually null for fresh pools)
        "liq": f(a.get("reserve_in_usd")),
        "vol": {w: f(vol.get(w)) for w in ("m5", "m15", "m30", "h1", "h6", "h24")},
        "chg": {w: f(pc.get(w)) for w in ("m5", "m15", "m30", "h1", "h6", "h24")},
        "buys": {w: t(w, "buys") for w in ("m5", "m15", "m30", "h1", "h6", "h24")},
        "sells": {w: t(w, "sells") for w in ("m5", "m15", "m30", "h1", "h6", "h24")},
        "buyers": {w: t(w, "buyers") for w in ("m15", "h1", "h6", "h24")},
        "sellers": {w: t(w, "sellers") for w in ("m15", "h1", "h6", "h24")},
        "traders": {w: t(w, "unique_traders") for w in ("m15", "h1", "h6", "h24")},
        "sources": [source],
        "url": f"https://www.geckoterminal.com/solana/pools/{a['address']}",
        "image": _img(tok.get("image_url")),
    }


def collect(client, network="solana", trending=("5m", "1h", "6h", "24h"), new_pages=5, top_pages=1,
            category_ids=(), log=print, trending_p2=("1h", "6h", "24h")):
    now = datetime.now(timezone.utc)
    plan = [(f"trending_{d}", lambda d=d: client.trending_pools(network, d)) for d in trending]
    plan += [(f"trending_{d}_p2", lambda d=d: client.trending_pools(network, d, 2)) for d in trending_p2]     # page 2 reaches the $50K-$500K coins that page 1 (the biggest movers) misses
    plan += [(f"new_p{p}", lambda p=p: client.new_pools(network, p)) for p in range(1, new_pages + 1)]
    plan += [(f"top_vol_p{p}", lambda p=p: client.top_pools(network, p)) for p in range(1, top_pages + 1)]
    plan += [(f"cat:{c}", lambda c=c: client.category_pools(c)) for c in category_ids]
    pools: dict[str, dict] = {}
    for label, call in plan:
        resp = call()
        if not resp:
            log(f"  - {label}: unavailable (skipped)")
            continue
        tokens = {i["id"]: i["attributes"] for i in resp.get("included", []) if i.get("type") == "token"}
        n = 0
        for p in resp.get("data", []):
            if not p.get("id", "").startswith(f"{network}_"):     # category pools span all networks
                continue
            row = normalise(p, tokens, label, now)
            if not row:
                continue
            n += 1
            if row["pool"] in pools:
                pools[row["pool"]]["sources"].append(label)
            else:
                pools[row["pool"]] = row
        log(f"  - {label}: {n} pools")
    # one row per token: keep the deepest-liquidity pool
    by_token: dict[str, dict] = {}
    npools: dict[str, int] = {}
    for r in pools.values():
        npools[r["token"]] = npools.get(r["token"], 0) + 1
        cur = by_token.get(r["token"])
        if cur is None or r["liq"] > cur["liq"]:
            if cur:
                r["sources"] = sorted(set(r["sources"] + cur["sources"]))
            by_token[r["token"]] = r
    for t, r in by_token.items():
        r["n_pools"] = npools.get(t, 1)                      # pools seen for this token in this scan (not all pools that exist)
    return list(by_token.values()), now
