"""Vamp / OG detection: a coin that copies an earlier token on the same story.

A coin is a VAMP of an earlier token when, among the tokens that came before it, one has
  - a near-identical name (normalised names equal, or >= 0.85 similar), or
  - the same ticker AND a name that shares a word / is at least half similar (a bare ticker clash with an unrelated name is NOT a vamp), or
  - the same cited X post (the post both coins say they ride),
and that earlier token has real presence (market cap >= $2K or liquidity >= $1K), so a dead mint with the same name does not count as the original.
The earliest token of the cluster is the OG (first launched); every later look-alike is a vamp of it. Candidates come from the same scan, from the Jupiter token search
and (when Jupiter is down) from the GeckoTerminal pool search, all free; launch times are the pool creation times those sources report.
"""
from __future__ import annotations
import re
from difflib import SequenceMatcher
from datetime import datetime, timezone

MIN_GAP_S = 120.0         # the original must be at least 2 minutes older
MIN_CAP, MIN_LIQ = 2000.0, 1000.0
_GENERIC = {"coin", "token", "sol", "solana", "the", "of", "on", "meme", "memecoin", "inu"}


def norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _words(s: str | None) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) >= 3 and w not in _GENERIC}


def _ratio(a: str | None, b: str | None) -> float:
    a, b = norm(a), norm(b)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def why_same(me: dict, o: dict) -> list[str]:
    """How a candidate relates to this coin: [] (unrelated) or a list of reasons."""
    out = []
    same_sym = bool(me.get("symbol")) and (me["symbol"] or "").upper() == (o.get("symbol") or "").upper() and len(norm(me["symbol"])) >= 2
    r = _ratio(me.get("name"), o.get("name"))
    shared = _words(me.get("name")) & _words(o.get("name"))
    if norm(me.get("name")) and norm(me.get("name")) == norm(o.get("name")):
        out.append("same name")
    elif r >= 0.85 and len(norm(me.get("name"))) >= 5:
        out.append("near-identical name")
    if same_sym and (r >= 0.7 or shared):
        out.append("same ticker")
    if set(me.get("tweets") or ()) & set(o.get("tweets") or ()):
        out.append("same cited post")
    return out


def _dt(x):
    if isinstance(x, datetime):
        return x if x.tzinfo else x.replace(tzinfo=timezone.utc)
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    except Exception:
        return None


def short_ca(ca: str) -> str:
    return f"{ca[:4]}…{ca[-4:]}" if ca and len(ca) > 12 else (ca or "")


def search_candidates(searched: list[dict] | None) -> list[dict]:
    """rec['peers'] (what the Jupiter / GeckoTerminal search found) -> candidate dicts."""
    return [{"token": p["ca"], "symbol": p.get("symbol"), "name": p.get("name"), "created": _dt(p.get("created_at")), "cap": p.get("mcap"), "liq": p.get("liq"),
             "url": p.get("url"), "src": p.get("src")} for p in searched or [] if p.get("ca")]


def detect(me: dict, scan_peers: list[dict] | None, searched: list[dict] | None) -> dict:
    """me: {token, symbol, name, created (datetime), tweets: [urls]}. scan_peers: [{token, symbol, name, created, cap, tweets}] (this scan).
    searched: rec['peers']. -> {'role': 'vamp' | 'og' | None, 'og': {...} | None, 'copies': [...], 'basis': [...]}"""
    cands: dict[str, dict] = {}
    for p in list(search_candidates(searched)) + [dict(x, src="scan") for x in (scan_peers or [])]:
        if p.get("token") and p["token"] != me["token"]:
            old = cands.get(p["token"])
            cands[p["token"]] = {**(old or {}), **{k: v for k, v in p.items() if v is not None}}
    mine = me.get("created")
    cluster = []
    for p in cands.values():
        basis = why_same(me, p)
        if not basis or not p.get("created"):
            continue
        present = (p["cap"] >= MIN_CAP) if p.get("cap") is not None else (p.get("liq") or 0) >= MIN_LIQ
        cluster.append({**p, "basis": basis, "present": present})
    none = {"role": None, "og": None, "copies": [], "basis": []}
    if not cluster or not mine:
        return none
    earlier = [p for p in cluster if p["present"] and (mine - p["created"]).total_seconds() >= MIN_GAP_S]
    later = [p for p in cluster if p["present"] and (p["created"] - mine).total_seconds() >= MIN_GAP_S]
    if earlier:
        og = min(earlier, key=lambda p: p["created"])
        # displaced: this copy already holds at least 3x the original's liquidity, so the liquidity moved to it (the safety filter lets it through)
        displaced = bool(me.get("liq") and og.get("liq") and me["liq"] >= 3 * og["liq"])
        return {"role": "vamp", "og": _view(og), "copies": [], "basis": og["basis"], "displaced": displaced}
    if later:
        later.sort(key=lambda p: p["created"])
        return {"role": "og", "og": None, "copies": [_view(p) for p in later], "basis": sorted({b for p in later for b in p["basis"]})}
    return none


def _view(p: dict) -> dict:
    ca = p["token"]
    return {"ca": ca, "short": short_ca(ca), "symbol": p.get("symbol"), "name": p.get("name"), "cap": p.get("cap"), "created_at": p["created"].isoformat() if p.get("created") else None,
            "url": p.get("url") or f"https://dexscreener.com/solana/{ca}", "src": p.get("src"), "basis": p.get("basis"), "liq": p.get("liq")}
