"""The three short blocks written for every coin (dashboard detail, Telegram; the table rows show the first line):

  Narrative  name, "tagline", the broader meta it belongs to (a cluster of coins in today's scan sharing a catalyst / keyword), its own post (unverified claims
             marked), the market backdrop when BTC / SOL moved a lot, and how credible the source is.
  Lead       venue, market cap, 1h volume, liquidity, 5m / 1h change, buys vs sells, and the safety read (RugCheck when reachable, else the scan's own data).
  Thesis     the play in one line, conviction with its reason, 'It dies if ...', then the copycat / vamp note.

Everything comes from fetched data: a missing field is left out, never guessed. No timestamps or relative times (the coin's age is the header badge only).
"""
from __future__ import annotations
import re
from . import mcap as mc

BACKDROP: dict = {}           # {'btc': pct24h, 'sol': pct24h}, set by the caller (scan / dashboard) from the cached CoinGecko price

STOP = set("""coin coins token tokens meme memes memecoin memecoins solana sol pump pumpfun fun official the and for with this that from your have will just into about
 more than what when they their there been were would could should only over some very like also than then them here after before good best new now one two inu cat dog ai
 crypto cryptocurrency bitcoin btc market price live news breaking today people world first time year years week days next last
 right around corner work works worked finished started starting getting ups downs everything nothing something anything while still never always every other those these being make made makes build building built community project projects launch launched launching join welcome together future home love life power money free much many most well even back going come coming take look need want know think feel see seen way ways keep made let lets make real true big small hold holding holders buy buying sell selling moon trade trading chart charts team dev devs
 based launchpad bags launches pad vault token
 http https www com org net app io xyz site page twitter status telegram discord github medium""".split())
VENUES = {"pumpswap": "PumpSwap", "pumpfun": "pump.fun", "raydium": "Raydium", "meteora": "Meteora", "orca": "Orca", "fluxbeam": "FluxBeam", "lifinity": "Lifinity",
          "moonshot": "Moonshot", "heaven": "Heaven", "bonk": "Bonk", "letsbonk": "LetsBONK.fun"}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9]{3,}", (text or "").lower()) if w not in STOP}


def keywords(name: str, symbol: str, texts: list[str]) -> list[str]:
    """Keyword set of a coin: words of its cited post / headlines / site text and of its name (a word glued into the name, 'Quantumglow', is found by prefix later)."""
    ws = set()
    for t in texts:
        ws |= _tokens(t)
    ws |= _tokens(re.sub(r"[^A-Za-z0-9 ]", " ", name or ""))
    return sorted(ws)


_CACHE: dict = {}


def clusters(comps: list[dict]) -> dict:
    """Meta clusters of the scan: keywords that at least 3 coins share (and no more than half of the scan). -> {kw: {'members': [comp...], 'n', 'cat', 'lead'}}"""
    key = (id(comps), len(comps))
    if _CACHE.get("key") == key:
        return _CACHE["val"]
    docs = [(c, set(c.get("kw") or ()), re.sub(r"[^a-z0-9]", "", (c.get("name") or c.get("symbol") or "").lower())) for c in comps if c.get("token")]
    n = len(docs)
    df: dict[str, list] = {}
    for c, kws, nm in docs:
        for k in kws:
            df.setdefault(k, []).append(c)
    out = {}
    for k, mem in df.items():
        if k in STOP:
            continue
        if len(k) < 5 and k not in ("gold", "iran", "fart", "pepe", "doge"):
            continue
        # a word glued into another coin's name ('Quantumglow') counts too
        extra = [c for c, kws, nm in docs if k not in kws and len(k) >= 5 and k in nm]
        mem = mem + extra
        if len(mem) < 3 or len(mem) > max(8, n * 0.5):
            continue
        cat = next((c for c in sorted(mem, key=lambda c: -(c.get("cap") or 0)) if c.get("cat") and k in c["cat"].lower()), None)
        lead = max(mem, key=lambda c: (c.get("vol_h1") or 0, c.get("cap") or 0))
        out[k] = {"kw": k, "members": mem, "n": len(mem), "cat": cat["cat"] if cat else None, "lead": lead}
    _CACHE["key"], _CACHE["val"] = key, out
    return out


def meta_of(token: str, comps: list[dict]) -> dict | None:
    """The biggest cluster this coin belongs to (None if it is alone on its story)."""
    best = None
    for k, c in clusters(comps).items():
        if any(m.get("token") == token for m in c["members"]):
            if best is None or (c["n"], len(k)) > (best["n"], len(best["kw"])):
                best = c
    return best


def top_meta(comps: list[dict]) -> dict | None:
    cl = list(clusters(comps).values())
    if not cl:
        return None
    c = max(cl, key=lambda c: (c["n"], sum((m.get("vol_h1") or 0) for m in c["members"])))
    lead = c["lead"]
    return {"kw": c["kw"], "name": f"{c['kw']} meta", "n": c["n"], "cat": c["cat"], "lead": {"symbol": lead.get("symbol"), "ca": lead.get("token"), "cap": lead.get("cap"),
            "vol_h1": lead.get("vol_h1"), "liq": lead.get("liq")}}


# ------------------------------------------------------------------------------------------------------------------------------ helpers
def pct(x, signed=True) -> str:
    return f"{x:+.0f}%" if signed else f"{x:.0f}%"


def _claim(text: str) -> bool:
    """A post that states a figure (a % move, a price, an amount) is a claim nobody checked."""
    return bool(re.search(r"\d+(\.\d+)?\s*(%|x\b|k\b|m\b|bn|million|billion)|\$\s?\d|\bup \d|\bdown \d", text or "", re.I))


def venue_name(dex_id: str | None) -> str | None:
    if not dex_id:
        return None
    return VENUES.get(dex_id.lower(), dex_id.replace("-", " ").title() if dex_id.islower() else dex_id)


def backdrop_line() -> str | None:
    b = BACKDROP or {}
    bits = []
    for k, lab, thr in (("btc", "BTC", 3.0), ("sol", "SOL", 4.0)):
        v = b.get(k)
        if v is not None and abs(v) >= thr:
            bits.append(f"{lab} {'up' if v > 0 else 'down'} {abs(v):.1f}%")
    return ("Market backdrop: " + " and ".join(bits) + " over 24 hours.") if bits else None


def trend_line(hit: dict | None) -> str | None:
    """Google Trends sentence for a term (meta keyword / the coin's reference). Only what the feed says: the query, the approximate searches."""
    if not hit:
        return None
    n = f" ({hit['traffic']} searches)" if hit.get("traffic") else ""
    if hit.get("in_query"):
        return f"Google searches for “{hit['term']}” are rising{n}."
    return f"Google Trends has “{hit['term']}” in the news behind the rising search “{hit['query']}”{n}."


def press_line(term: str | None, hits: list[dict]) -> str | None:
    pubs = list(dict.fromkeys(h["source"] for h in hits))[:3]
    if not term or not pubs:
        return None
    who = pubs[0] if len(pubs) == 1 else ", ".join(pubs[:-1]) + " and " + pubs[-1]
    return f"{who} {'is' if len(pubs) == 1 else 'are'} covering “{term}”."


def tg_line(n_ca: int, n_ticker: int) -> str | None:
    n = n_ca + n_ticker
    if not n:
        return None
    if n_ca:
        return f"Mentioned in {n} public Telegram channel{'s' if n != 1 else ''}."
    return f"Its ticker is mentioned in {n} public Telegram channels."


THEME_DESC = {"Tech / AI": "a tech and AI token", "Animal": "an animal-themed token", "Politics / Celebrity": "a politics and celebrity token", "Gaming": "a gaming token",
              "Finance / DeFi": "a DeFi token", "Viral": "a token born from a viral moment"}


def punchy(c: str | None) -> bool:
    """A coin's own slogan: 2 to 8 words and not a definition, a feature list or a launchpad pitch. Anything longer is never pasted."""
    if not c:
        return False
    words = c.split()
    return 2 <= len(words) <= 8 and not re.search(r"[()]|\b(is|are|was|were)\s+(a|an|the|first|one|our|your)\b|\blaunch(es|ed|ing)?\b|pump\.fun|launchpad|first-of-its|\bplatform\b|https?:", c, re.I)


def narrative(name: str, tagline: str | None, meta: dict | None, symbol: str, post: dict | None, headline: str | None, news_src: str | None,
              own_account: bool | None, followers: int | None, handle: str | None, strength: str, descriptor: str | None = None,
              meta_extra: list | None = None, coin_extra: list | None = None) -> tuple[str, str]:
    """-> (narrative text, first sentence for the table row). meta_extra: Trends / press sentences about the meta; coin_extra: Telegram / pump.fun sentences."""
    head = name
    if tagline and punchy(tagline):
        head += f", “{tagline}”"
    elif descriptor and not meta:
        head += f", {descriptor}"
    if meta:
        head += f", a spin-off of the {meta['kw']} meta"
    head += "."
    out = [head]
    if meta and meta.get("cat"):
        out.append(f"Today's {meta['kw']} meta, {meta['n']} coins in the scan, runs on “{meta['cat']}”.")
    elif meta:
        out.append(f"Today's {meta['kw']} meta has {meta['n']} coins in the scan.")
    out += [x for x in (meta_extra or []) if x]
    if post and (not meta or not meta.get("cat") or post["text"].lower()[:60] not in meta["cat"].lower()):
        out.append(f"Its X post says “{post['text']}”" + (" (unverified)." if _claim(post["text"]) else "."))
    if headline and not post:
        out.append(f"A headline says “{headline}”" + (f" ({news_src})" if news_src else "") + (" (unverified)." if _claim(headline) else "."))
    out += [x for x in (coin_extra or []) if x]
    b = backdrop_line()
    if b and meta:                                   # the market backdrop matters for a coin riding a market-wide meta
        out.append(b)
    if not post and not headline and not (meta and meta.get("cat")):
        out.append("No catalyst found yet: no recent post, headline or feed hint mentions this coin.")
    if post:
        if followers is not None:
            out.append(f"Source post is from a {followers:,}-follower account" + (", probably the dev." if (followers < 1000 and own_account is not False) else "."))
        elif own_account:
            out.append("Source post is from the coin's own X account, so probably the dev.")
        elif own_account is False and handle:
            out.append(f"Source post is from @{handle}, not the coin's own account.")
    return " ".join(out), head


def lead(name: str, t: dict, dex: dict | None, jup: dict | None, rug: dict | None, e: dict) -> str | None:
    bits = []
    first = f"Lead: {name}"
    v = venue_name((dex or {}).get("dex_id") or t.get("dex_id"))
    first += f" on {v}." if v else "."
    bits.append(first)
    cap = t.get("cap_usd")
    nums = []
    if cap:
        nums.append(f"About {mc.fmt(cap)} {'FDV' if t.get('cap_kind') == 'FDV' else 'market cap'}")
    vol = t.get("vol_h1") if t.get("vol_h1") is not None else (dex or {}).get("vol_h1")
    if vol:
        nums.append(f"{mc.fmt(vol)} volume in 1 hour")
    if t.get("liq"):
        nums.append(f"{mc.fmt(t['liq'])} liquidity")
    if nums:
        bits.append(", ".join(nums) + ".")
    ch = (dex or {}).get("chg") or {}
    m5 = ch.get("m5") if ch.get("m5") is not None else t.get("chg_m5")
    h1 = ch.get("h1") if ch.get("h1") is not None else t.get("chg_h1")
    m5 = m5 if m5 is not None and abs(m5) >= 0.5 else None             # "down 0%" says nothing
    h1 = h1 if h1 is not None and abs(h1) >= 0.5 else None
    mv = []
    if m5 is not None:
        mv.append(f"{'Up' if m5 >= 0 else 'Down'} {abs(m5):.0f}% in 5 minutes")
    if h1 is not None:
        mv.append(f"{abs(h1):.0f}% in 1 hour" if mv and (m5 >= 0) == (h1 >= 0) else f"{'up' if h1 >= 0 else 'down'} {abs(h1):.0f}% in 1 hour" if mv else f"{'Up' if h1 >= 0 else 'Down'} {abs(h1):.0f}% in 1 hour")
    tx = (dex or {}).get("txns") or {}
    br = (t.get("metrics") or {}).get("buy_ratio_1h")
    if tx.get("buys") is None and t.get("buys_h1") is not None and t.get("sells_h1") is not None:
        tx = {"buys": t["buys_h1"], "sells": t["sells_h1"]}
    if tx.get("buys") is not None and tx.get("sells") is not None:
        mv_txt = f"{tx['buys']:,} buys vs {tx['sells']:,} sells"
    elif br is not None:
        mv_txt = f"{br * 100:.0f}% of 1h trades are buys"
    else:
        mv_txt = None
    if mv:
        bits.append(" and ".join(mv) + (f", {mv_txt}." if mv_txt else "."))
    elif mv_txt:
        bits.append(mv_txt[0].upper() + mv_txt[1:] + ".")
    # safety
    holders = (rug or {}).get("holders") or (jup or {}).get("holders") or e.get("holder_count")
    safe = []
    if holders:
        safe.append(f"{int(holders):,} holders")
    if e.get("top10_pct_ex_lp") is not None:
        safe.append(f"top 10 excluding the pool hold {e['top10_pct_ex_lp']:.1f}%")
    mint = (rug or {}).get("mint_revoked") if rug else (None if e.get("mint_authority") in (None, "unknown") else e.get("mint_authority") == "no")
    frz = (rug or {}).get("freeze_revoked") if rug else (None if e.get("freeze_authority") in (None, "unknown") else e.get("freeze_authority") == "no")
    if mint is True and frz is True:
        safe.append("mint and freeze revoked")
    elif mint is False or frz is False:
        safe.append("mint " + ("revoked" if mint else "NOT revoked") + " and freeze " + ("revoked" if frz else "NOT revoked") if (mint is not None and frz is not None) else
                    ("mint NOT revoked" if mint is False else "freeze NOT revoked"))
    dev = ((jup or {}).get("audit") or {}).get("dev_pct")
    if dev is not None:
        safe.append(f"creator holds {dev:.0f}%" if dev >= 1 else "creator balance 0")
    elif (rug or {}).get("creator_balance") == 0:
        safe.append("creator balance 0")
    if rug is not None:
        risks = rug.get("risks") or []
        safe.append("no risks flagged" if not risks else "risks flagged: " + ", ".join(risks[:3]))
    if safe:
        bits.append(("RugCheck: " if rug is not None else "Safety: ") + ", ".join(safe) + ".")
    ins = (rug or {}).get("insiders")
    if ins:
        bits.append(f"It found {ins:,} insider wallets" + (", so it may be bundled." if ins >= 20 else "."))
    return " ".join(bits)


def _copy_note(sym: str, vm: dict, peers: list[dict]) -> str | None:
    """peers: other tokens with this ticker or a near-identical name [{symbol, name, cap}]."""
    if vm and vm.get("role") == "vamp":
        o = vm["og"]
        return f"It is a vamp of ${o['symbol']}" + (f" ({mc.fmt(o['cap'])})" if o.get("cap") else "") + "; the original is linked in the sources, so check the CA before buying."
    if vm and vm.get("role") == "og":
        uniq = list(dict.fromkeys(f"${c['symbol']}" for c in vm["copies"]))
        names = ", ".join(uniq[:3])
        n = len(vm["copies"])
        if n > 3:
            return f"It is the OG: {n} vamps, including {names}, came after it, so use only this CA."
        return f"It is the OG: the vamp{'s' if n != 1 else ''} {names} came after it, so use only this CA."
    ps = [p for p in peers if p.get("name") or p.get("symbol")][:4]
    if not ps:
        return None
    labs = ", ".join(p.get("name") or p.get("symbol") for p in ps)
    if all((p.get("cap") or 0) < 2000 for p in ps):
        return f"Other copycat tickers ({labs}) are all under $2K and dead, so use only this CA."
    return "Copycats: " + ", ".join(f"{p.get('name') or p.get('symbol')} ({mc.fmt(p['cap']) if p.get('cap') else 'cap unknown'})" for p in ps) + ". Use only this CA."


def thesis(name: str, sym: str, meta: dict | None, tagline: str | None, t: dict, dex: dict | None, rug: dict | None, conviction: str | None, strength: str,
           confirmed: bool, fresh_post: bool, vm: dict, peers: list[dict], kill_levels: dict) -> str:
    cap = t.get("cap_usd")
    play = "an early " if t.get("cap_status") == "early" else "a "
    play += f"spin-off of the {meta['kw']} meta" if meta else ("play on its own story" if strength not in ("NONE", "THIN") else "momentum play with no confirmed story")
    b = (BACKDROP or {}).get("btc")
    if b is not None and b <= -3:
        play += " that rides BTC weakness"
    tx = (dex or {}).get("txns") or {}
    br = (t.get("metrics") or {}).get("buy_ratio_1h")
    ratio = (tx["buys"] / tx["sells"]) if tx.get("buys") and tx.get("sells") else None
    if (ratio is not None and ratio >= 1.3) or (ratio is None and br is not None and br >= 0.6):
        play += ", with strong buy pressure"
    elif (ratio is not None and ratio <= 0.8) or (ratio is None and br is not None and br <= 0.4):
        play += ", with sellers in control"
    out = [f"Thesis: {play}."]
    conv = (conviction or "").lower()
    if conv:
        why = []
        if cap and cap >= 75000:
            why.append(f"it's already near {mc.fmt(cap)}")
        if (rug or {}).get("insiders", 0) >= 20:
            why.append("insider wallets may be bundled")
        if not confirmed:
            why.append("no outside source confirms it yet")
        elif fresh_post:
            why.append("the story is fresh and sourced")
        if t.get("liq") and t["liq"] < 25000:
            why.append("liquidity is thin")
        head = f"Conviction is {conv}" if conv in ("high", "medium", "low") else f"The call is {conv}"
        out.append(head + (": " + " and ".join(why[:2]) + "." if why else "."))
    dies = []
    if meta:
        dies.append(f"the {meta['kw']} meta fades")
    if b is not None and b <= -3:
        dies.append("BTC bounces")
    if (rug or {}).get("insiders", 0) >= 20:
        dies.append("the insider wallets dump")
    dev = None
    if kill_levels.get("liq"):
        dies.append(f"liquidity falls below {mc.fmt(kill_levels['liq'])}")
    if kill_levels.get("cap"):
        dies.append(f"market cap drops under {mc.fmt(kill_levels['cap'])}")
    if dies:
        out.append("It dies if " + (", ".join(dies[:-1]) + ", or " + dies[-1] if len(dies) > 1 else dies[0]) + ".")
    note = _copy_note(sym, vm, peers)
    if note:
        out.append(note)
    return " ".join(out)
