"""Analyst-plan enrichment: token info (security, GT score, categories, holder distribution) and top holders
(holder concentration excluding LP/burn wallets). Results are cached in SQLite to stay call-efficient."""
from __future__ import annotations
import re

# CoinGecko category ids too generic to be useful as a narrative
GENERIC_CATEGORIES = {"pump-fun", "solana-meme", "meme", "memecoin", "solana-ecosystem", "pumpfun", "bonk-fun"}


SCHEMA_V = 3     # bump to invalidate cached enrichment when summarise() semantics change


def _yes(v) -> bool:
    return str(v).lower() in ("yes", "true", "1")


_HANDLE = re.compile(r"^@?[A-Za-z0-9_]{1,30}$")


def _text(x, cap):
    x = " ".join(str(x or "").split())
    return (x[:cap - 1].rstrip() + "…") if len(x) > cap else x


def profile(a: dict) -> dict:
    """Public profile fields from token info (description, website, socials). Untrusted text: capped and cleaned,
    only http(s) links kept, handles validated; the dashboard escapes everything."""
    sites = [w for w in (a.get("websites") or []) if isinstance(w, str) and w.lower().startswith(("http://", "https://"))][:2]
    tw, tg = a.get("twitter_handle"), a.get("telegram_handle")
    out = {"description": _text(a.get("description"), 400) or None, "websites": [_text(w, 120) for w in sites],
           "twitter": tw.lstrip("@") if isinstance(tw, str) and _HANDLE.match(tw) else None,
           "telegram": tg.lstrip("@") if isinstance(tg, str) and _HANDLE.match(tg) else None,
           "discord_url": a.get("discord_url") if isinstance(a.get("discord_url"), str) and a["discord_url"].startswith("http") else None,
           "gt_verified": a.get("gt_verified"), "coingecko_coin_id": a.get("coingecko_coin_id")}
    if tw and not out["twitter"]:
        out["twitter_malformed"] = True
    return out


def summarise(info: dict | None, holders: dict | None) -> dict:
    """Reduce raw API responses to the handful of fields Tailwind uses (no raw wallet lists stored)."""
    out: dict = {"_v": SCHEMA_V}

    def attrs(resp):
        d = (resp or {}).get("data")
        d = d[0] if isinstance(d, list) and d else d       # API sometimes returns [] / list for unknown tokens
        return d.get("attributes", {}) if isinstance(d, dict) else {}

    a = attrs(info)
    if a:
        dist = (a.get("holders") or {}).get("distribution_percentage") or {}
        out.update({
            "gt_score": a.get("gt_score"),
            "mint_authority": a.get("mint_authority"), "freeze_authority": a.get("freeze_authority"),
            "is_honeypot": a.get("is_honeypot"),
            "dev_holding_pct": float(a.get("developer_holding_percentage") or 0),
            "holder_count": (a.get("holders") or {}).get("count"),
            "top10_pct_incl_lp": float(dist["top_10"]) if dist.get("top_10") else None,
            "categories": a.get("categories") or [], "category_ids": a.get("gt_category_ids") or [],
            "has_socials": bool(a.get("websites") or a.get("twitter_handle") or a.get("telegram_handle")),
            **profile(a),
            "launchpad_done": (a.get("launchpad_details") or {}).get("completed"),
        })
    hs = attrs(holders).get("holders") or []
    if hs:
        real = [h for h in hs if not h.get("label")]              # drop LP / labelled infra wallets
        pct = [float(h["percentage"]) for h in real if h.get("percentage") is not None]
        if pct and len(pct) == len(real):                         # API returns null % when token supply is unknown
            out["top10_pct_ex_lp"] = round(sum(pct[:10]), 2)
            out["top1_pct_ex_lp"] = round(pct[0], 2)
        else:
            out["holders_pct_unknown"] = True                     # shown as "-", never penalised
    elif len(out) > 1:
        out["_partial"] = True            # holder data not indexed yet (very new token) -> unknown, retry soon
    return out if len(out) > 1 else {}


def risk_from(e: dict) -> tuple[list[str], float]:
    """Flags and score penalty from enrichment data."""
    flags, pen = [], 0.0
    if _yes(e.get("is_honeypot")):
        flags.append("HONEYPOT"); pen += 40
    if _yes(e.get("mint_authority")):
        flags.append("MINT_AUTH"); pen += 15
    if _yes(e.get("freeze_authority")):
        flags.append("FREEZE_AUTH"); pen += 12
    t10, t1 = e.get("top10_pct_ex_lp"), e.get("top1_pct_ex_lp")
    if t10 is not None and t10 > 40:
        flags.append("HOLDER_CONC"); pen += 10
    elif t10 is not None and t10 > 25:
        flags.append("HOLDERS_TOP10>25%"); pen += 4
    if t1 is not None and t1 > 10:
        flags.append("WHALE>10%"); pen += 8
    if (e.get("dev_holding_pct") or 0) > 10:
        flags.append("DEV_HOLD>10%"); pen += 8
    if e.get("gt_score") is not None and e["gt_score"] < 35:
        flags.append("LOW_GT_SCORE"); pen += 5
    return flags, pen


def apply(row: dict, e: dict) -> None:
    """Mutate a scored row: add enrichment, flags, penalty and CoinGecko-category themes."""
    row["enrich"] = e
    flags, pen = risk_from(e)
    sig = row["sig"]
    sig["flags"] = sig["flags"] + [f for f in flags if f not in sig["flags"]]
    sig["score"] = round(max(sig["score"] - pen, 0), 1)
    sig["enrich_penalty"] = pen
    row["cg_categories"] = [c for c, cid in zip(e.get("categories", []), e.get("category_ids", []))
                            if cid not in GENERIC_CATEGORIES]


def enrich_rows(client, store, rows: list[dict], top_n: int = 25, ttl_min: int = 60, log=print) -> int:
    """Enrich the top_n rows (by current score). Returns number of API calls spent."""
    spent = 0
    for r in rows[:top_n]:
        e = store.cache_get(r["token"], ttl_min)
        if e is None:
            before = client.calls
            info = client.token_info(r["token"])
            holders = client.top_holders(r["token"])
            e = summarise(info, holders)
            spent += client.calls - before
            if e:
                store.cache_put(r["token"], e)
        if e:
            apply(r, e)
    return spent
