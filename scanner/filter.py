"""Junk-coin filter and default ranking for the dashboard list and alerts.

A coin is junk when the data we already have shows a hard fault: thin liquidity,
bundled or insider-heavy wallets on RugCheck, an active mint or freeze authority,
concentrated holders, or no clear story. Missing data (RugCheck down, unknown
authorities, no holder breakdown) is not junk by itself.

Default list: non-junk only, sorted Strong > Emerging > Thin, then 1h volume desc.
Pass show_all=1 to include junk. Alerts never fire for junk coins.
"""
from __future__ import annotations

LIQ_MIN = 10_000.0
TOP10_MAX = 50.0
INSIDER_HIGH = 20          # same count the write-up already treats as "may be bundled"

REASON_LOW_LIQ = "liquidity under $10K"
REASON_BUNDLED = "bundled wallets"
REASON_INSIDERS = "high insider share"
REASON_MINT = "mint authority not revoked"
REASON_FREEZE = "freeze authority not revoked"
REASON_TOP10 = "top 10 holders over 50%"
REASON_NO_STORY = "no clear story"

STRENGTH_RANK = {"STRONG": 3, "EMERGING": 2, "THIN": 1, "NONE": 0}


def _num(v):
    if v is None or v is False:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _yes(v) -> bool:
    return str(v).lower() in ("yes", "true", "1")


def _top10(enrich: dict | None):
    e = enrich or {}
    for k in ("top10_pct_ex_lp", "top10_pct_incl_lp"):
        n = _num(e.get(k))
        if n is not None:
            return n
    return None


def _vol_h1(coin: dict) -> float:
    n = _num(coin.get("vol_h1"))
    if n is not None:
        return n
    return _num((coin.get("vol") or {}).get("h1")) or 0.0


def _authority_active(rug: dict | None, revoked_key: str, enrich_value) -> bool:
    """True only when a source explicitly says the authority is still active."""
    if isinstance(rug, dict) and revoked_key in rug and rug[revoked_key] is not None:
        return rug[revoked_key] is False
    return _yes(enrich_value)


def rug_from(row: dict) -> dict | None:
    """Pull a RugCheck summary off a scan row, lore cache record, or lore_view."""
    if not isinstance(row, dict):
        return None
    if isinstance(row.get("rug"), dict):
        return row["rug"]
    for key in ("lore", "lore_view", "lore_rec"):
        src = row.get(key)
        if isinstance(src, dict) and isinstance(src.get("rug"), dict):
            return src["rug"]
    return None


def classify(coin: dict, rug: dict | None = None) -> dict:
    """Return {junk, junk_reasons} for one coin. Does not mutate the coin."""
    reasons: list[str] = []
    liq = _num(coin.get("liq"))
    if liq is not None and liq < LIQ_MIN:
        reasons.append(REASON_LOW_LIQ)

    rug = rug if isinstance(rug, dict) else rug_from(coin)
    if isinstance(rug, dict):
        risks = [str(x).lower() for x in (rug.get("risks") or [])]
        if any("bundl" in x for x in risks):
            reasons.append(REASON_BUNDLED)
        ins = _num(rug.get("insiders"))
        if ins is not None and ins >= INSIDER_HIGH:
            reasons.append(REASON_INSIDERS)

    enrich = coin.get("enrich") or {}
    if _authority_active(rug, "mint_revoked", enrich.get("mint_authority")):
        reasons.append(REASON_MINT)
    if _authority_active(rug, "freeze_revoked", enrich.get("freeze_authority")):
        reasons.append(REASON_FREEZE)

    t10 = _top10(enrich)
    if t10 is not None and t10 > TOP10_MAX:
        reasons.append(REASON_TOP10)

    strength = coin.get("narr_strength") or coin.get("strength")
    if strength in ("NONE", "No clear story") or coin.get("strength_label") == "No clear story":
        reasons.append(REASON_NO_STORY)

    return {"junk": bool(reasons), "junk_reasons": reasons}


def apply(coin: dict, rug: dict | None = None) -> dict:
    """Set coin['junk'] and coin['junk_reasons']; return the same classify dict."""
    out = classify(coin, rug)
    coin["junk"], coin["junk_reasons"] = out["junk"], out["junk_reasons"]
    return out


def stamp(coin: dict, rug: dict | None = None) -> dict:
    """Apply flags and copy them onto coin['card'] (and coin['hidden']) so the UI can hide drop-in."""
    out = apply(coin, rug)
    coin["hidden"] = out["junk"]
    card = coin.get("card")
    if isinstance(card, dict):
        card["junk"] = out["junk"]
        card["junk_reasons"] = list(out["junk_reasons"])
        card["hidden"] = out["junk"]
    return out


def is_junk(coin: dict, rug: dict | None = None) -> bool:
    if "junk" in coin and rug is None:
        return bool(coin["junk"])
    return classify(coin, rug)["junk"]


def sort_key(coin: dict):
    """Default list order: Strong > Emerging > Thin > no story, then 1h volume desc."""
    st = coin.get("narr_strength") or coin.get("strength") or ""
    return (-STRENGTH_RANK.get(st, 0), -_vol_h1(coin))


def counts(assessed: list[dict], shown: list[dict], show_all: bool = False) -> dict:
    """shown vs hidden, for the API payload so the UI can say 'N hidden'."""
    junk_n = sum(1 for c in assessed if c.get("junk"))
    hidden_in_shown = sum(1 for c in shown if c.get("junk"))
    return {
        "show_all": bool(show_all),
        "shown": len(shown),
        "hidden": hidden_in_shown if show_all else junk_n,   # 'N hidden' for the UI, whether or not junk is in the list
        "junk": junk_n,
        "clean": len(assessed) - junk_n,
        "excluded": 0 if show_all else junk_n,
    }


def select(coins: list[dict], show_all: bool = False, top: int | None = None) -> tuple[list[dict], dict]:
    """Sort, drop junk unless show_all, optionally cut to `top`. Applies flags first."""
    assessed = list(coins)
    for c in assessed:
        if "junk" not in c or (c.get("card") and "junk" not in (c.get("card") or {})):
            stamp(c)
        else:
            c["hidden"] = bool(c["junk"])
            card = c.get("card")
            if isinstance(card, dict):
                card.setdefault("junk", c["junk"])
                card.setdefault("junk_reasons", list(c.get("junk_reasons") or []))
                card["hidden"] = c["junk"]
    assessed.sort(key=sort_key)
    shown = assessed if show_all else [c for c in assessed if not c["junk"]]
    if top is not None:
        shown = shown[:top]
    return shown, counts(assessed, shown, show_all)
