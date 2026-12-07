"""Write-up text for every coin (dashboard detail, Telegram, list row).

  thesis        1-2 punchy sentences: the story this coin rides (from token-specific
                evidence), the play, and what kills it. A vamp gets a short clause
                naming the original ticker and its market cap.
  thesis_short  the first sentence, clipped to ~110 characters, for the home list.
  lead          one sentence of numbers: venue, FDV/market cap, 1h volume, liquidity,
                buys vs sells, and the key RugCheck result.
  first         alias of thesis_short (list fallback the UI still reads).

The story comes only from gathered evidence about this token, ranked:
a cited X post, then a news headline, then a social mention, then a meta link
to other coins in the scan. Website and token-page taglines are never the story.
If the evidence is thin: "No clear story yet, trading on the {meta}." or
"No clear story yet." Every figure comes from scan data. No invented numbers.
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
    """Kept for older callers. Taglines are never used as the story."""
    if not c:
        return False
    words = c.split()
    return 2 <= len(words) <= 8 and not re.search(
        r"[()]|\b(is|are|was|were)\s+(a|an|the|first|one|our|your)\b|\blaunch(es|ed|ing)?\b|pump\.fun|launchpad|first-of-its|\bplatform\b|https?:",
        c, re.I)


# words that must never appear in the write-up
_MEME = re.compile(r"\bmeme[\s-]?coins?\b", re.I)
_BANNED = re.compile(r"meme\s?coin|memecoin|why now|\bearly:|\bago\b", re.I)


def scrub(text: str) -> str:
    """Drop banned phrases from source wording so a headline like 'quantum meme coins surge' can still be used honestly."""
    x = _MEME.sub("", text or "")
    x = re.sub(r"\s{2,}", " ", x).strip(" ,;:-–—")
    return x


def _tidy(text: str, n: int = 160) -> str:
    x = re.sub(r"https?://\S+|pic\.x\.com/\S+", " ", str(text or ""))
    x = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]+", " ", x)
    x = re.sub(r"(?i)^\s*(?:\W*)(just in|breaking(?: news)?|alert|update|news)\s*[:\-–—!]*\s*", "", x.strip())
    x = " ".join(x.split()).strip(" •·-–—:")
    x = re.sub(r"\s*(?:…|\.\.\.)+\s*$", "", x)
    x = x if len(x) <= n else x[:n].rsplit(" ", 1)[0].rstrip(" ,;:-•")
    x = x.rstrip(".!") if x.count(".") <= 1 else x
    return scrub(x)


def short_hook(text: str, limit: int = 70) -> str:
    """A short hook made only of words from the source (no invented details)."""
    t = _tidy(text, limit + 40)
    if not t:
        return ""
    m = re.search(r"\b(?:on|about|over|regarding)\s+(.{8,})$", t, re.I)
    tail = m.group(1).rstrip(".!") if m else ""
    # only a tight noun phrase: 'on quantum-resistant encryption', not 'on Solana after ...'
    if tail and 8 <= len(tail) <= limit and not re.search(r"\b(after|before|as|when|while|because|and|but|then)\b", tail, re.I) \
            and not re.match(r"(solana|ethereum|bitcoin|pump\.fun|raydium)\b", tail, re.I):
        return tail
    if len(t) <= limit:
        return t
    return t[:limit].rsplit(" ", 1)[0].rstrip(",;:")


def about_token(text: str, name: str | None, symbol: str | None, mint: str | None = None) -> bool:
    """True when the text is actually about this token (name, ticker or CA), not a related-but-not-about item."""
    from .confirm import title_matches
    return bool(title_matches(text, name, symbol, mint))


def pick_evidence(ev: dict | None, name: str | None = None, symbol: str | None = None, token: str | None = None) -> tuple[str | None, str | None]:
    """Ranked token-specific evidence: cited X post > news headline > social mention.
    -> (hook text, source tag like 'per the X post') or (None, None).
    A cited X post is already attached to this token, so it always counts.
    News and social mentions must match the name, ticker or CA."""
    ev = ev or {}
    post = ev.get("post") or {}
    text = (post.get("text") if isinstance(post, dict) else None) or ev.get("post_text")
    if text and _tidy(text):
        return short_hook(text), "per the X post"
    headline = ev.get("headline")
    marked = ev.get("headline_about")
    if headline and marked is not False and (marked or about_token(headline, name, symbol, token)):
        hook = short_hook(headline)
        if hook:
            src_name = ev.get("news_src")
            tag = f"per the {src_name} headline" if src_name else "per the headline"
            return hook, tag
    for s in ev.get("social") or []:
        title = s.get("title") if isinstance(s, dict) else None
        if not title:
            continue
        # mention-counts and "live on pump.fun" are signals, not a story about what the coin is
        if re.search(r"^mentioned in \d+|^live-streaming on pump|^live on pump", title, re.I) or len(title.strip()) < 8:
            continue
        if not (s.get("about") or about_token(title, name, symbol, token)):
            continue
        hook = short_hook(title)
        if not hook:
            continue
        kind = (s.get("kind") or s.get("provider") or "social").lower()
        who = s.get("source") or s.get("label")
        if kind == "reddit":
            tag = f"per {who}" if who and str(who).startswith("r/") else "per a Reddit post"
        elif kind in ("telegram", "tg"):
            tag = "per Telegram"
        elif kind == "x":
            tag = "per an X mention"
        else:
            tag = f"per {who}" if who else "per a social mention"
        return hook, tag
    return None, None


def _cap1(s: str) -> str:
    s = (s or "").strip()
    return s[0].upper() + s[1:] if s else s


def _hook_clause(hook: str) -> str:
    """Turn a hook into a mid-sentence phrase: 'the X headline' or a quoted short line."""
    h = hook.strip().rstrip(".!")
    if not h:
        return ""
    words = h.split()
    if re.search(r"(?<![\w-])(headline|news|post|clip|video)(?![\w-])", h, re.I):
        return h if h.lower().startswith("the ") else f"the {h}"
    if len(words) <= 6:
        body = h
        if h[0].isupper() and (len(h) == 1 or not h[1].isupper()):
            body = h[0].lower() + h[1:]
        return f"the {body} headline"
    if len(h) <= 70:
        return f"“{h}”"
    return f"“{h[:67].rsplit(' ', 1)[0].rstrip(',;:')}”"


def _story_line(hook: str | None, src: str | None, meta: dict | None, vm: dict | None) -> str:
    vamp = ""
    if vm and vm.get("role") == "vamp" and vm.get("og"):
        o = vm["og"]
        vamp = f", a vamp of ${o['symbol']}" + (f" ({mc.fmt(o['cap'])})" if o.get("cap") else "")
    elif vm and vm.get("role") == "og" and vm.get("copies"):
        n = len(vm["copies"])
        vamp = f", the original, with {n} vamp{'s' if n != 1 else ''} after it"
    depth = ""
    if meta and meta.get("n"):
        depth = f", {meta['n']} coins deep"
    if hook and src:
        clause = _hook_clause(hook)
        if meta:
            line = f"Rides the {meta['kw']} meta off {clause}, {src}{depth}{vamp}."
        else:
            line = f"Rides {clause}, {src}{vamp}."
        return _cap1(line)
    if meta:
        return _cap1(f"No clear story yet, trading on the {meta['kw']} meta{vamp}.")
    if vamp:
        return _cap1(f"No clear story yet{vamp}.")
    return "No clear story yet."


def _hold_dies(t: dict, meta: dict | None, rug: dict | None, kill_levels: dict | None) -> str | None:
    """Second sentence from real scan numbers only."""
    kill_levels = kill_levels or {}
    vol = t.get("vol_h1")
    holds = f"Holds if volume stays above {mc.fmt(vol)}/h" if vol else None
    dies = []
    if meta:
        dies.append(f"the {meta['kw']} meta cools")
    if kill_levels.get("liq"):
        dies.append(f"liquidity drops under {mc.fmt(kill_levels['liq'])}")
    elif kill_levels.get("cap"):
        dies.append(f"market cap drops under {mc.fmt(kill_levels['cap'])}")
    if not holds and not dies:
        return None
    if holds and dies:
        tail = " or ".join(dies) if len(dies) <= 2 else (", ".join(dies[:-1]) + ", or " + dies[-1])
        return f"{holds}; dies if {tail}."
    if holds:
        return holds + "."
    return "Dies if " + (" or ".join(dies) if len(dies) <= 2 else (", ".join(dies[:-1]) + ", or " + dies[-1])) + "."


def thesis_short(text: str, limit: int = 110) -> str:
    """First sentence of the thesis, clipped on a word boundary to ~110 characters.
    Trailing comma-clauses are dropped first so the list line does not end mid-phrase."""
    text = (text or "").strip()
    if not text:
        return ""
    first = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0].strip()
    if len(first) <= limit:
        return first
    parts = first.rstrip(".!?").split(", ")
    while len(parts) > 1:
        cand = ", ".join(parts) + "."
        if len(cand) <= limit:
            return cand
        parts.pop()
    cut = first[:limit].rsplit(" ", 1)[0].rstrip(" ,;:–—-")
    return cut if cut else first[:limit]


def lead(name: str, t: dict, dex: dict | None, jup: dict | None, rug: dict | None, e: dict) -> str | None:
    """One sentence of numbers. Missing fields are omitted, never guessed."""
    bits = []
    v = venue_name((dex or {}).get("dex_id") or t.get("dex_id"))
    if v:
        bits.append(f"on {v}")
    cap = t.get("cap_usd")
    if cap:
        bits.append(f"{mc.fmt(cap)} {'FDV' if t.get('cap_kind') == 'FDV' else 'market cap'}")
    vol = t.get("vol_h1") if t.get("vol_h1") is not None else (dex or {}).get("vol_h1")
    if vol:
        bits.append(f"{mc.fmt(vol)} volume in 1 hour")
    if t.get("liq"):
        bits.append(f"{mc.fmt(t['liq'])} liquidity")
    tx = (dex or {}).get("txns") or {}
    if tx.get("buys") is None and t.get("buys_h1") is not None and t.get("sells_h1") is not None:
        tx = {"buys": t["buys_h1"], "sells": t["sells_h1"]}
    br = (t.get("metrics") or {}).get("buy_ratio_1h")
    if tx.get("buys") is not None and tx.get("sells") is not None:
        bits.append(f"{tx['buys']:,} buys vs {tx['sells']:,} sells")
    elif br is not None:
        bits.append(f"{br * 100:.0f}% of 1h trades are buys")
    # key RugCheck result (one): insiders, mint/freeze, or a flagged risk
    rug_bit = None
    if rug is not None:
        ins = rug.get("insiders") or 0
        risks = rug.get("risks") or []
        mint = rug.get("mint_revoked")
        frz = rug.get("freeze_revoked")
        if ins >= 20:
            rug_bit = f"RugCheck found {ins:,} insider wallets"
        elif mint is False or frz is False:
            rug_bit = "RugCheck: " + " and ".join(
                x for x in (("mint NOT revoked" if mint is False else None), ("freeze NOT revoked" if frz is False else None)) if x
            )
        elif risks:
            rug_bit = "RugCheck flags " + ", ".join(risks[:2])
        elif mint is True and frz is True:
            holders = rug.get("holders")
            rug_bit = "RugCheck: mint and freeze revoked" + (f", {int(holders):,} holders" if holders else "")
        elif rug.get("holders"):
            rug_bit = f"RugCheck: {int(rug['holders']):,} holders"
    if rug_bit:
        bits.append(rug_bit)
    if not bits:
        return None
    # one sentence, leading 'On Venue' or starting with the first number
    if bits[0].startswith("on "):
        head, rest = bits[0], bits[1:]
        if not rest:
            return _cap1(head) + "."
        if len(rest) == 1:
            return _cap1(f"{head}, {rest[0]}.")
        return _cap1(head + ", " + ", ".join(rest[:-1]) + ", and " + rest[-1] + ".")
    if len(bits) == 1:
        return _cap1(bits[0] + ".")
    return _cap1(", ".join(bits[:-1]) + ", and " + bits[-1] + ".")


def _copy_note(sym: str, vm: dict, peers: list[dict]) -> str | None:
    """peers: other tokens with this ticker or a near-identical name [{symbol, name, cap}]. Unused in the short thesis; kept for callers."""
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
           confirmed: bool, fresh_post: bool, vm: dict, peers: list[dict], kill_levels: dict, ev: dict | None = None) -> str:
    """1-2 sentences. tagline, conviction and confirmation are ignored (kept in the signature so older callers still work)."""
    ev = ev or {}
    hook, src = pick_evidence(ev, name, sym, ev.get("token"))
    # never let a leftover tagline or self-description become the hook
    if hook and tagline and _tidy(hook).lower() == _tidy(tagline).lower():
        hook, src = None, None
    line = _story_line(hook, src, meta, vm)
    # holds/dies only when there is a real story; the fallback stays one honest line
    hold = _hold_dies(t or {}, meta, rug, kill_levels or {}) if hook else None
    out = line if not hold else f"{line} {hold}"
    # hard stop on banned phrasing (should not be generated, but a source hook might slip)
    if _BANNED.search(out):
        out = _BANNED.sub("", out)
        out = re.sub(r"\s{2,}", " ", out).strip()
    return out


def compose(name: str, sym: str, meta: dict | None, t: dict, dex: dict | None, rug: dict | None, strength: str,
            vm: dict | None, peers: list[dict] | None, kill_levels: dict | None, ev: dict | None = None,
            jup: dict | None = None, enrich: dict | None = None, tagline: str | None = None,
            conviction: str | None = None, confirmed: bool = False, fresh_post: bool = False) -> dict:
    """Build the write-up fields the UI reads: thesis, lead, thesis_short, first."""
    th = thesis(name, sym, meta, tagline, t or {}, dex, rug, conviction, strength or "", confirmed, fresh_post, vm or {}, peers or [], kill_levels or {}, ev)
    short = thesis_short(th)
    ld = lead(name, t or {}, dex, jup, rug, enrich or {})
    return {"thesis": th, "thesis_short": short, "lead": ld, "first": short}


def narrative(name: str, tagline: str | None, meta: dict | None, symbol: str, post: dict | None, headline: str | None, news_src: str | None,
              own_account: bool | None, followers: int | None, handle: str | None, strength: str, descriptor: str | None = None,
              meta_extra: list | None = None, coin_extra: list | None = None, ev: dict | None = None, **kw) -> tuple[str, str]:
    """Backward-compatible shim: returns (thesis, thesis_short). Taglines, follower counts and 'who is pushing it' are ignored."""
    ev = dict(ev or {})
    if post and not ev.get("post"):
        ev["post"] = post if isinstance(post, dict) else {"text": post}
        if handle and isinstance(ev["post"], dict) and not ev["post"].get("handle"):
            ev["post"]["handle"] = handle
    if headline and not ev.get("headline"):
        ev["headline"] = headline
        ev["news_src"] = news_src
        ev["headline_about"] = True  # caller already chose this headline
    t = kw.get("t") or {}
    packed = compose(name, symbol, meta, t, kw.get("dex"), kw.get("rug"), strength, kw.get("vm"), kw.get("peers") or [], kw.get("kill_levels") or {}, ev)
    return packed["thesis"], packed["thesis_short"]
