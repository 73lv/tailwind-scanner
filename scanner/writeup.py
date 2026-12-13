"""Write-up text for every coin (dashboard detail, Telegram, list row).

The thesis is built ONLY from X information: the posts the xwatch feed ingested for the coin, X-search candidate posts
tied to it, and the post its own X link cites. Website text, token-page descriptions, news and CoinGecko categories are never an input.

  thesis_lines  the template fallback (used when there is no handwritten thesis). Never a keyword-meta
    "there's chatter on x about <keyword>" / "so i think $TICKER could run as a <topic> play" line.
    Only real-data lines:
    - if buys clearly exceed sells: "there's signs of real buying, N buys vs M sells in the last hour."
    - (removed, Adam) the "@handle posted about it on x." line is never written by the template
    - otherwise, a real non-promo X post tied to the coin is quoted: '"..." - @handle on x.'
    - otherwise: "no clear story on x yet, it's just trading on momentum." ("researching\u2026" while the coin has not been researched yet)
  A handwritten thesis (ingest, thesis_source=written) overrides this. The UI still prefixes line 1 with 'thesis:'.
  thesis        the lines joined; thesis_short the first line, clipped; lead is always empty.

No labels, no 'holds if', no 'dies if', no vamp mention (the card shows the vamp badge), no timestamps, no age, no invented numbers.
"""
from __future__ import annotations
import re
from . import mcap as mc

BACKDROP: dict = {}           # {'btc': pct24h, 'sol': pct24h}, set by the caller (scan / dashboard) from the cached CoinGecko price

STOP = set("""coin coins token tokens meme memes memecoin memecoins solana sol pump pumpfun fun official the and for with this that from your have will just into about
 more than what when they their there been were would could should only over some very like also than then them here after before good best new now one two inu cat dog ai
 crypto cryptocurrency bitcoin btc market price live news breaking today people world first time year years week days next last
 right around corner work works worked finished started starting getting ups downs everything nothing something anything while still never always every other those these being make made makes build building built community project projects launch launched launching join welcome together future home love life power money free much many most well even back going come coming take look need want know think feel see seen way ways keep made let lets make real true big small hold holding holders buy buying sell selling moon trade trading chart charts team dev devs
 based launchpad bags launches pad vault token called calls call says said saying
 http https www com org net app io xyz site page twitter status telegram discord github medium""".split())
VENUES = {"pumpswap": "PumpSwap", "pumpfun": "pump.fun", "raydium": "Raydium", "meteora": "Meteora", "orca": "Orca", "fluxbeam": "FluxBeam", "lifinity": "Lifinity",
          "moonshot": "Moonshot", "heaven": "Heaven", "bonk": "Bonk", "letsbonk": "LetsBONK.fun"}


# words that never name a meta: generic, promo, platform and filler words
JUNK_META = set("""viral views view boxes box version versions meta metas coin coins token tokens post posts posted posting video videos link links follow followers thread tweet tweets
 today tonight tomorrow yesterday hello great happy amazing awesome check gift giveaway gem gems moon mooning pump pumping dump dumping launch launching launched lfg bullish bearish airdrop
 presale contract address chart charts degen degens ape aped aping fomo shill shilling alpha early sniper snipe trending trend narrative narratives story stories thing things stuff
 people everyone everybody someone anyone guys fam frens gang wagmi ngmi send sent sending bought selling holding hold holder holders buyers sellers buying market volume liquidity
 price prices cap mcap token's dexscreener dextools birdeye jupiter raydium pumpswap photo image images picture pictures gif memes meme memecoin memecoins community team project
 projects official update updates news watch watching look looking really actually literally basically honestly finally already again always never maybe probably welcome best better
 good nice cool crazy insane huge massive epic legendary first latest brand fresh live right going gonna wanna gotta lets chain different
 which whose whom what where there their theirs theyre thats whats dont cant wont isnt doesnt didnt youre hasnt havent wasnt werent itll hes shes known doing calling causing called does done being having wallet wallets blockchain crypto transaction transactions nickname private public another longer companies company issue issues statement joint announce announces announced announcement article articles published report reports headline media wild times full week weeks month months year years days night morning evening hours minutes seconds soon later long short high higher lower down over under back next last ever
 wait waiting want wants need needs make makes making made take takes taking took come comes coming came goes went getting gets give gives giving gave tell tells told said says
 think thinks thought feel feels felt know knows knew seen sees show shows showing showed time feeling vibes vibe energy mood move moves moving ready keep keeps kept stay stays
 such same each both many much more most less least lots lot bunch plenty around across along through within without between against during while until since because though although
 whole entire total totally absolutely completely definitely seriously clearly obviously simply just only even still yet already
 holy fuck fucking fucked shit shitty damn hell okay ok wtf omg lol lmao bro dude man read reads reading symbol symbols name names word words rn nobody somehow literally everything anything nothing
 leads lead leading explore explores discover discovers join joins joined claim claims scan scans scanned vamp vamps vamped million millions billion billions thousand thousands hundred
 activity queue spot spots solanas charity bonk
 running runs ran play plays played playing work works worked working start starts started starting end ends ended ending open opens opened opening close closes closed closing
 happen happens happened happening things thing something nothing anything everything someone anyone everyone""".split())


_ING_OK = ("mining", "gaming", "staking", "banking", "farming", "building", "trading", "betting", "lending", "streaming", "hacking")


def _verbish(w: str) -> bool:
    """'blowing', 'quickly': an action or adverb is never a meta keyword."""
    return (len(w) >= 6 and w.endswith("ing") and w not in _ING_OK) or (len(w) >= 5 and w.endswith("ly"))


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9]{3,}", (text or "").lower()) if w not in STOP and w not in JUNK_META and not _verbish(w)}


def keywords(name: str, symbol: str, texts: list[str]) -> list[str]:
    """Keyword set of a coin for meta clusters: the words of its X posts only (never website text, never news, never its own name)."""
    ws = set()
    own = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", f"{name or ''} {symbol or ''}")}
    for t in texts:
        ws |= _tokens(_post_clean(t)) - own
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
        if k in STOP or k in JUNK_META or k in _GENERIC_META:
            continue
        if len(k) < 5 and k not in ("gold", "iran", "fart", "pepe", "doge"):
            continue
        if " " not in k and (k in _GENERIC_META or k in JUNK_META):   # a single generic word is never a meta name
            continue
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
    cl = [c for c in clusters(comps).values() if " " in (c.get("kw") or "") or ((c.get("kw") or "") not in _GENERIC_META and (c.get("kw") or "") not in JUNK_META and (c.get("kw") or "") not in STOP)]
    cl = [c for c in cl if c.get("kw") and not (c["kw"] in _GENERIC_META or (len(c["kw"].split()) == 1 and c["kw"] in _GENERIC_META))]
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
_BANNED = re.compile(r"meme\s?coin|memecoin|why now|\bearly:|\bago\b|\bholds if\b|\bdies if\b|\bconviction\b|^\s*(thesis|lead|narrative):", re.I)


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


_VOWEL_SOUND_NO = re.compile(r"(?i)^(uni|use|usu|eu|one|once|ubi|ura)")
_CONSONANT_SOUND_YES = re.compile(r"(?i)^(hour|honest|honou?r|heir|x\b|f\b|l\b|m\b|n\b|r\b|s\b|h\b)")


def _art(phrase: str) -> str:
    """'a' or 'an' for the phrase that follows ('an ai play', 'a quantum play', 'an hour')."""
    w = (phrase or "").strip()
    if not w:
        return "a"
    if _CONSONANT_SOUND_YES.match(w):
        return "an"
    if re.match(r"(?i)[aeiou]", w) and not _VOWEL_SOUND_NO.match(w):
        return "an"
    return "a"


# ---- plain-word meta names and a plain-words event ------------------------------------------------------------------
_PLAIN = [(r"\babandoned (?:their )?employment\b", "quit their jobs"), (r"\bemployment\b", "jobs"), (r"\bcryptocurrenc(?:y|ies)\b", "crypto"),
          (r"\butili[sz]ing\b", "using"), (r"\bpurchas(?:e|ed|ing)\b", "buy")]
_AUX = set("your you our we their they my his her him them very important older newer new a an the is are was were be been it its it's this that these those now can will has have had of to in on at for and or but with as by from not just so very more most".split())
_SKIP_POST = re.compile(r"(?i)^(fun fact|did you know|gm\b|gn\b|good morning|good night|lol|lmao|\W*$)|\?\s*$")
_CAT_DROP = re.compile(r"(?i)\b(themed?|ecosystem|solana|memes?|coins?|tokens?|pump\.?fun|launchpad|bags|\(.*?\))\b|[()]")
_GENERIC_META = {"called", "something", "really", "thing", "things", "people", "today", "making", "using",                 "chain", "different", "activity", "leads", "explore", "discover", "another", "others", "same",                 "similar", "whatever", "somehow", "stuff", "word", "words", "name", "names", "symbol", "symbols",                 "move", "moves", "play", "plays", "coin", "token", "meta", "narrative"}


def _camel_words(name: str) -> list[str]:
    return re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", name or "")


def _segment(kw: str, vocab: set[str]) -> list[str] | None:
    """Split a glued lowercase slug into known words (vocab = words seen in names / evidence), fewest words first."""
    n = len(kw)
    best: list[list[str] | None] = [None] * (n + 1)
    best[0] = []
    for i in range(1, n + 1):
        for j in range(max(0, i - 14), i):
            w = kw[j:i]
            if best[j] is not None and w in vocab and (best[i] is None or len(best[j]) + 1 < len(best[i])):
                best[i] = best[j] + [w]
    out = best[n]
    return out if out and 2 <= len(out) <= 4 else None


def humanize_meta(meta: dict | None, name: str | None = None, ev: dict | None = None) -> str | None:
    """A readable name for the meta, never a glued slug. Order: given label/display name, the slug itself when it is a plain word,
    the slug split on the CamelCase words of the coin / cluster names, a split on words seen in the evidence. None if still unreadable."""
    if not meta:
        return None
    for k in ("label", "display", "display_name"):
        if meta.get(k):
            return str(meta[k]).strip().lower()
    kw = str(meta.get("kw") or "").strip().lower()
    if not kw or kw in _GENERIC_META or kw in JUNK_META or kw in STOP or re.search(r"(.)\1\1", kw):      # 'gyaaaat' is a ticker joke, not a meta name
        return None
    names = [name] + [m.get("name") or m.get("symbol") for m in (meta.get("members") or []) if isinstance(m, dict)]
    for nm in names:
        ws = [w.lower() for w in _camel_words(nm or "")]
        for i in range(len(ws)):
            for j in range(i + 1, len(ws) + 1):
                if "".join(ws[i:j]) == kw and j - i >= 2 and j - i <= 4:
                    return " ".join(ws[i:j])
    if len(kw) <= 12:
        return kw
    vocab = {w.lower() for nm in names for w in _camel_words(nm or "") if len(w) >= 2}
    texts = []
    evd = ev or {}
    for x in ((evd.get("post") or {}).get("text") if isinstance(evd.get("post"), dict) else None, evd.get("headline")):
        texts.append(x or "")
    vocab |= {w for tx in texts for w in re.findall(r"[a-z]{3,}", tx.lower())}
    vocab |= {"economically", "exploited", "traders", "trader", "quantum", "resistant", "security", "meta", "gold", "frog", "dog", "cat", "space", "cow"}
    seg = _segment(kw, vocab)
    return " ".join(seg) if seg else None


def _clause(text: str) -> str | None:
    """'about how gen z traders abandoned employment to trade ...' -> 'how gen z traders quit their jobs to trade' (plain words, no quotes)."""
    x = _tidy(text, 220)
    m = re.search(r"\babout\s+((?:how\s+)?.{12,}?)(?:\s+(?:only|but|and then|while|because)\b|[.!?;]|$)", x, re.I)
    if not m:
        return None
    c = scrub(m.group(1)).strip(" ,;:-")
    for pat, rep in _PLAIN:
        c = re.sub(pat, rep, c, flags=re.I)
    words = c.split()
    if len(words) < 4:
        return None
    if len(words) > 12:
        c = " ".join(words[:12])
    return c


def _topic_in(text: str, keys: set[str]) -> str | None:
    """A short noun phrase around the first related word of the text ('quantum security'), None when nothing related is there."""
    for seg in re.split(r"[.!?;:,\n]+|\s[-–—]\s", scrub(text).lower()):
        toks = re.findall(r"[a-z][a-z0-9'’-]*", seg)
        for i, tk in enumerate(toks):
            base = re.sub(r"['’]s$", "", tk).rstrip("s")
            if len(base) >= 4 and any(base.startswith(k) for k in keys):
                lo = i - 1 if i > 0 and toks[i - 1] not in _AUX and len(toks[i - 1]) >= 3 and not toks[i - 1].endswith(("ing", "ed", "ly")) else i
                hi = i + 1
                if i + 1 < len(toks) and not re.search(r"['’]s$", tk) and toks[i + 1] not in _AUX and len(toks[i + 1]) >= 4 and not toks[i + 1].endswith(("ing", "ed", "ly")):
                    hi = i + 2
                return " ".join(re.sub(r"['’]s$", "", w) for w in toks[lo:hi]) or None
    return None


def _signs(t: dict | None, dex: dict | None = None) -> str | None:
    """The signs clause, with 'smart money, N tracked wallets hold it' folded in when tracked smart wallets really hold the coin."""
    from . import smartwallets
    base = _signs_core(t, dex)
    smart = smartwallets.signs_phrase((t or {}).get("smart"))
    if not smart:
        return base
    if not base:
        return f"there's signs of {smart}"
    pre = "there's signs of "
    return f"{pre}{smart}, and {base[len(pre):]}" if base.startswith(pre) else f"{pre}{smart}"


def _signs_core(t: dict | None, dex: dict | None = None) -> str | None:
    """A signs clause built only from real scan numbers. None when there is nothing solid to say."""
    t, dex = t or {}, dex or {}
    buys = t.get("buys_h1")
    sells = t.get("sells_h1")
    if buys is None:
        tx = (dex.get("txns") or {})
        buys, sells = tx.get("buys"), tx.get("sells")
    vol = t.get("vol_h1")
    if vol is None:
        vol = dex.get("vol_h1")
    try:
        buys = int(buys) if buys is not None else None
        sells = int(sells) if sells is not None else None
    except (TypeError, ValueError):
        buys = sells = None
    try:
        vol = float(vol) if vol is not None else None
    except (TypeError, ValueError):
        vol = None
    if buys is not None and sells is not None and sells >= 0 and buys > 0:
        if sells == 0 and buys >= 4:
            return f"there's signs of strong demand, {buys} buys and no sells in the last hour"
        if sells > 0 and buys >= int(sells * 1.7):
            return "there's signs of real buying, buys almost double sells in the last hour"
        if sells > 0 and buys >= sells * 1.15:
            return f"there's signs of real buying, {buys} buys vs {sells} sells in the last hour"
    return None


def _verb(t: dict | None, strength: str | None) -> str:
    t = t or {}
    buys, sells = t.get("buys_h1"), t.get("sells_h1")
    try:
        if buys is not None and sells is not None and int(sells) >= 0 and int(buys) > int(sells):
            return "could run"
    except (TypeError, ValueError):
        pass
    if (strength or "") in ("STRONG", "EMERGING"):
        return "could run"
    return "has room"


def _angle(name: str | None, sym: str, label: str | None) -> str:
    """'a quantum play' / 'an ai play'. label is the readable meta / topic / category, or None."""
    if label:
        return f"{_art(label)} {label} play"
    words = [w for w in _camel_words(name or "") if len(w) >= 2 and w.lower() not in {"the", "coin", "inu", "cat", "dog", "token"}]
    if words and len(" ".join(words[:2])) <= 20:
        ph = " ".join(w.lower() for w in words[:2])
        return f"{_art(ph)} {ph} play"
    return "the story on its chart"


def _context(label: str | None) -> str:
    return f"the {label} meta is picking up" if label else "attention is picking up around this one"


def _vamp_sentence(vm: dict | None) -> str | None:
    if not vm or vm.get("role") != "vamp" or not vm.get("og"):
        return None
    o = vm["og"]
    tick = o.get("symbol") or "OG"
    cap = f" ({mc.fmt(o['cap'])})" if o.get("cap") else ""
    return f"it's a vamp of ${tick}{cap}, so check the ca."


def _lc_keep(s: str, proper: list[str] | None = None) -> str:
    """Lowercase the thesis, but keep $TICKER, @handles, and given proper names as written."""
    hold: dict[str, str] = {}
    def stash(m):
        k = f"\x00{len(hold)}\x00"
        hold[k] = m.group(0)
        return k
    tmp = re.sub(r"\$[A-Za-z0-9_]+(?:\.\d+[KMBkmb]?)?|@[A-Za-z0-9_]+", stash, s)
    for name in sorted({n for n in (proper or []) if n and len(n) > 1}, key=len, reverse=True):
        tmp = re.sub(re.escape(name), stash, tmp, flags=re.I)
    tmp = tmp.lower()
    for k, v in hold.items():
        tmp = tmp.replace(k, v)
    tmp = re.sub(r"\ban x post\b", "an X post", tmp)
    tmp = re.sub(r"\ban x mention\b", "an X mention", tmp)
    return tmp


def _trim(s: str, n: int) -> str:
    s = " ".join((s or "").split()).strip()
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0].rstrip(",;:–—-")
    return cut + ("." if s.rstrip().endswith(".") and not cut.endswith(".") else "")


def thesis_short(text: str, limit: int = 110) -> str:
    """The first clause up to and including the 'so i think' opportunity, clipped to `limit` characters."""
    text = (text or "").strip()
    if not text:
        return ""
    m = re.search(r"(.*?so i think\b[^.!?]*)", text, re.I | re.S)
    if m:
        clause = m.group(1).strip().rstrip(",;:")
        if not clause.endswith("."):
            clause += "."
        return _trim(clause, limit)
    first = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0].strip()
    return _trim(first, limit)


def lead(name: str, t: dict, dex: dict | None, jup: dict | None, rug: dict | None, e: dict) -> str | None:
    """Deprecated: the Lead block was removed. Kept so older callers do not break. Always returns empty."""
    return ""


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


# ---- X posts: the only input of the thesis ------------------------------------------------------------------------------
_URL = re.compile(r"https?://\S+|pic\.(?:x|twitter)\.com/\S+|\b(?:t\.co|x\.com|twitter\.com)/\S+", re.I)
_CA_RE = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
_EMOJI = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d]+")
_SHILL = re.compile(r"(?i)\b(i|i'm|im|i've|ive|i'll|my|mine|me|we|we're|our|ours|us|you|your|you're|u|ur|let's|lets|buy|bought|ape|aped|aping|send|join|follow|retweet|rt|dm|lfg|gem|gems|moon|mooning|pump|pumping|presale|airdrop|giveaway|ca|dyor|nfa|bag|bags|bullish|bearish|dex|dexscreener|chart|launch|launched|launching|community|telegram|tg|website|socials?|link|contract)\b|\d+(?:\.\d+)?\s?x\b|\b\d+%")
_FINITE = re.compile(r"(?i)\b(is|are|was|were|be|been|has|have|had|will|can|could|would|should|may|might|must|just|now|got|get|gets|going|do|does|did|need|needs|just|says|said|say|announced|announces|launches|plans|wants|shows|makes|made|takes|took|goes|went|becomes|became|breaks|break|hits|hit)\b")
_LEAD_JUNK = {"and", "but", "so", "then", "also", "just", "now", "wow", "yes", "yeah", "ok", "okay", "look", "hey", "breaking", "update", "alert", "news", "well", "still", "plus", "because", "while", "when", "if", "that", "this", "these", "those", "it", "its", "it's", "there", "here", "the"}
_TAIL_JUNK = {"now", "today", "tonight", "says", "said", "say", "and", "or", "but", "of", "to", "in", "on", "at", "for", "with", "the", "a", "an", "is", "are", "was", "were", "that", "this", "as", "by", "from", "so", "then", "than", "into"}
_AMBIG = re.compile(r"(?i)\b(he|she|him|her|his|hers|they|them|their|it|its|it's|this|these|those|maybe|literally|lol|lmao|rn|ngl|imo|tbh|idk|bro|bruh|wtf|omg|gonna|wanna|gotta)\b")
_BAD_END = ("ly", "ed", "ing", "ful", "ous", "able", "ish", "ive", "ily")
HONEST_LINE = "no clear story on x yet, it's just trading on momentum."


def _post_clean(text: str) -> str:
    """A post's plain words: no links, @handles, $cashtags, contract addresses, emoji or '#'."""
    x = _URL.sub(" ", str(text or ""))
    x = _CA_RE.sub(" ", x)
    x = re.sub(r"(?<![A-Za-z0-9_])[@$][A-Za-z0-9_]+", " ", x)
    x = re.sub(r"(?i)^\s*rt\s*:?\s*", "", x)
    x = x.replace("#", "")
    x = x.replace("|", " ")
    x = _EMOJI.sub(" ", x)
    return " ".join(x.split())


def _handle_in(s) -> str:
    m = re.search(r"@([A-Za-z0-9_]{1,15})", str(s or ""))
    return m.group(1) if m else ""


def x_posts(ev: dict | None) -> list[dict]:
    """The X posts tied to this coin: [{handle, text, watch}] — xwatch feed matches (mentions + catalysts), the post its X link cites, and X social items."""
    from . import xwatch
    ev = ev or {}
    out, seen = [], set()

    def add(handle, text):
        text = str(text or "").strip()
        h = str(handle or "").lstrip("@")
        key = re.sub(r"\W+", "", _post_clean(text).lower())[:80]
        if not text or not key or key in seen:
            return
        seen.add(key)
        out.append({"handle": h, "text": text, "watch": h.lower() in xwatch.WATCH_SET})
    xw = ev.get("x_watch") or {}
    for it in list(xw.get("catalysts") or []) + list(xw.get("mentions") or []):
        if isinstance(it, dict):
            add(it.get("handle"), it.get("text") or it.get("title"))
    p = ev.get("post")
    if isinstance(p, dict):
        add(p.get("handle"), p.get("text"))
    for s in ev.get("social") or []:
        if isinstance(s, dict) and str(s.get("kind") or s.get("provider") or "").lower() in ("x", "x_watch", "x_search", "twitter"):
            add(s.get("handle") or _handle_in(s.get("source")), s.get("title") or s.get("text"))
    out.sort(key=lambda q: 0 if q["watch"] else 1)
    return out


def _own_words(name: str | None, sym: str | None) -> set[str]:
    return {w.lower() for w in _camel_words(name or "") + re.findall(r"[A-Za-z]+", sym or "") if len(w) >= 3}


def _is_own(handle: str, own: set[str], own_handles, sym: str | None = None) -> bool:
    h = (handle or "").lstrip("@").lower()
    if not h:
        return False
    if h in {str(x).lstrip("@").lower() for x in (own_handles or [])}:
        return True
    sl = (sym or "").lower()
    return any(w in h for w in own if len(w) >= 4 or (w == sl and len(w) >= 3))


def _qualifies(w: str, raw: str, own: set[str], allow_own: bool = False) -> bool:
    if raw.upper() == raw and w == "ai":
        return True
    if len(w) < 4 or w in STOP or w in JUNK_META or w in _AUX or w in _TAIL_JUNK or w in _LEAD_JUNK or re.search(r"(.)\1\1", w) or not w.isascii():
        return False
    if len(w) >= 5 and w.endswith(("ed", "ly")):                 # verbs and adverbs are not subjects
        return False
    if len(w) >= 6 and w.endswith("ing") and w not in ("mining", "gaming", "staking", "banking", "farming", "building"):
        return False
    if w in own and not allow_own:
        return False
    return True


def _segments(clean: str):
    for seg in re.split(r"[.!?;:,\n]+|\s[-–—]\s", clean):
        toks = re.findall(r"[A-Za-z][A-Za-z'’]*", seg)
        if toks:
            yield toks


def topic_of(posts: list[dict], name: str | None, sym: str | None, own_handles=None) -> tuple[str | None, set[str]]:
    """What the coin's X posts are about, as a readable phrase ('quantum security'), and the words it is made of. (None, set()) when no post names a clear subject.
    Generic, promo and function words are never a subject; neither are verbs and adverbs. The coin's own name is never a subject on its own (only inside a phrase with another word). A lone word from a single post must be a proper noun ('SpaceX') or a long, specific word."""
    own = _own_words(name, sym)
    scores: dict[tuple, set] = {}
    proper: set[tuple] = set()
    for i, q in enumerate(posts):
        clean = _post_clean(q["text"])
        if len(clean.split()) < 3 or sum(ch.isascii() for ch in clean) < 0.8 * len(clean):
            continue
        who = (q.get("handle") or "").lower() or f"anon{i}"
        for toks in _segments(clean):
            ws = [re.sub(r"['’]s$", "", t.lower()) for t in toks]
            good = [_qualifies(w, t, own, True) and "'" not in w and "’" not in w for w, t in zip(ws, toks)]
            caps = [(j > 0 and t[:1].isupper()) or t.isupper() and len(t) >= 3 or bool(re.search(r"[a-z][A-Z]", t)) for j, t in enumerate(toks)]
            for j, w in enumerate(ws):
                if good[j]:
                    scores.setdefault((w,), set()).add(who)
                    if caps[j]:
                        proper.add((w,))
                if good[j] and j + 1 < len(ws) and good[j + 1] and not (w in own and ws[j + 1] in own):
                    scores.setdefault((w, ws[j + 1]), set()).add(who)
                    if j + 2 < len(ws) and good[j + 2]:
                        scores.setdefault((w, ws[j + 1], ws[j + 2]), set()).add(who)
    best, bkey = None, None
    for key, whos in scores.items():
        n, text = len(whos), " ".join(key)
        if len(key) == 1:
            if key[0] in own or key[0] in _GENERIC_META:    # the coin's own name, or a lone generic word, is not the subject
                continue
            if n < 2 and key not in proper and (len(text) < 9 or text.endswith(_BAD_END)):
                continue
            if n < 2 and key in proper and len(text) < 5:
                continue
        if len(text) < 5:
            continue
        k = (n, len(text))                                  # more accounts first, then the more specific (longer) phrase
        if bkey is None or k > bkey:
            best, bkey = key, k
    return (" ".join(best), set(best)) if best else (None, set())


_HYPE = re.compile(r"(?i)\b(free|awesome|insane|finally|vibes?|clean|amazing|incredible|massive|huge|entirely|world.s most|ultimate|lore|vamp\w*|million\w*|billion\w*|end of the day|next \d*x|moon\w*|gems?)\b")
_DANGLING = {"a", "an", "the", "of", "with", "for", "to", "in", "on", "at", "by", "from", "full", "and", "or", "but", "its", "his", "her", "their", "our", "my", "your", "this", "that"}


def paraphrase(text: str, topic_words: set[str], name: str | None = None, sym: str | None = None, topic: str | None = None) -> str | None:
    """What a post says, in plain lowercase words, for 'posted about ...'. None when it is a shill, first-person, a question or too thin to restate."""
    clean = _post_clean(text)
    if not clean or sum(ch.isascii() for ch in clean) < 0.9 * len(clean):
        return None
    if len(_SHILL.findall(clean)) >= 2:                      # a shill post is not restated
        return None
    post_words = set(re.findall(r"[a-z]+", clean.lower().replace("'s", "")))
    if topic_words and not (topic_words & post_words):       # the catalyst must be a post about the subject named in line 1
        return None
    cands = []
    for seg in re.split(r"(?<!\d)[.!?]+(?!\d)|[;\n]+|\s[-–—]\s|:\s", clean):
        seg = re.sub(r"(?i)^\W*(?:we|i|you|everyone|people)\s+(?:really\s+|all\s+|urgently\s+)?(?:need|needs|want|wants|should|must|think about|talk about|are talking about)\s+(?:to\s+)?(?:talk about\s+|think about\s+)?", "", seg.strip())
        words = seg.strip(" ,;:-–—\"'“”()[]").split()
        while words and words[0].lower().strip(",") in _LEAD_JUNK:
            words.pop(0)
        if len(words) < 2 or _SHILL.search(" ".join(words)) or _AMBIG.search(" ".join(words)) or _SKIP_POST.search(" ".join(words)) or re.search(r"\d", " ".join(words)):
            continue
        if re.search(r"(?i)meme\s?coin|memes?\b", " ".join(words)):
            continue
        if _HYPE.search(" ".join(words)) or words[-1].lower().strip(",") in _DANGLING:
            continue                                              # promo talk, a hype idiom or a clause that stops mid-thought is not restated
        if len(words) > 13:                                       # a long sentence is cut only at a comma or a conjunction, never mid-clause
            cut = max([i for i, w in enumerate(words[:13]) if w.endswith(",")] or [-1])
            if cut >= 4:
                words = words[:cut + 1]
            else:
                conj = [i for i, w in enumerate(words[:13]) if i >= 5 and w.lower() in ("and", "but", "which", "that", "while", "before", "after", "because", "so", "then", "as", "where", "when")]
                if not conj:
                    continue
                words = words[:conj[-1]]
        words = [w.rstrip(",") if i == len(words) - 1 else w for i, w in enumerate(words)]
        while words and words[-1].lower().strip(",") in _TAIL_JUNK:
            words.pop()
        low = [w.lower().strip(",") for w in words]
        content = [w for w in low if len(w) >= 4 and w not in STOP and w not in JUNK_META and w not in _AUX and w.isascii()]
        if len(words) < 5 and (_FINITE.search(" ".join(words)) or any(w.lower().endswith("ed") and len(w) > 4 for w in words)):
            continue                                              # a short clause with a verb is a fragment ('polymarket answered')
        if len(words) < 2 or not (len(set(content)) >= 2 or any(len(c) >= 8 for c in content)):
            continue
        hit = any(re.sub(r"[^a-z]", "", w) in topic_words for w in low) if topic_words else False
        cands.append((0 if hit else 1, -len(content), " ".join(low)))
    if not cands:
        return None
    cands.sort()
    clause = scrub(cands[0][2]).strip(" ,;:-")
    clause = re.sub(r"\s+", " ", clause)
    for pat, rep in _PLAIN:
        clause = re.sub(pat, rep, clause, flags=re.I)
    if len(clause.split()) < 2:
        return None
    m = re.search(r"\b(?:on|about|over|regarding|around)\s+(.+)$", clause)         # 'big tech issues a statement on quantum-resistant encryption' -> 'quantum-resistant encryption'
    if m and 2 <= len(m.group(1).split()) <= 9 and not _FINITE.search(m.group(1)) and (not topic_words or any(re.sub(r"[^a-z]", "", w) in topic_words for w in m.group(1).split())):
        return m.group(1)
    if re.match(r"(?i)(how|why|what|when|where|who)\b", clause) or not _FINITE.search(clause):
        return clause
    return f"how {clause}"                                  # a declarative clause: 'posted about how older protocols are no longer secure'


# ---------------------------------------------------------------------------------------------------------------- placeholders and promo
RESEARCHING_LINE = "researching\u2026"       # shown instead of the no-story line while a coin has not been researched yet
_PLACEHOLDER = re.compile(r"(?i)^\W*(?:thesis:\s*)?(?:no clear story|no story\b|no narrative|researching\b)")
_GENERIC_FLOW = re.compile(r"(?i)^\W*(?:thesis:\s*)?there.?s signs of real (?:buying|selling)\b")
# a promo / shill post: a call, a group to join, an invite link, a big multiplier, a DM-for-promo. Kept narrow so a normal crypto story is never matched.
PROMO_RX = re.compile(r"""(?ix)
    \bmy\s+(?:calls?|gems?|picks?|bags?|alpha|signals?)\b
  | \bjoin\s+(?:my|our|us|the|now|vip|free|premium|early)\b[^.!?\n]{0,24}\b(?:telegram|tg|discord|group|channel|chat|community|calls?|alpha)\b
  | \bjoin\s+(?:telegram|tg|discord)\b
  | \b(?:t\.me|telegram\.me|discord\.gg)/
  | \b(?:[5-9]|[1-9]\d{1,3})\s?x\b
  | \b(?:dm|message)\s+(?:me\s+)?(?:for|to)\s+(?:promo|promos|promotion|collab|shill|listing|marketing|calls?|signals?)\b
  | \bdm\s+(?:me|us)\s+for\b
  | \b(?:vip|alpha|premium|private|paid|free)\s+(?:group|channel|chat|signals?|calls?)\b
  | \bcalls?\s+(?:channel|group)\b
  | \b(?:signals?|calls?)\s+(?:group|channel)\b
  | \bpresale\b | \bgiveaway\b | \bairdrop\s+(?:alert|live|incoming)\b
  | \b(?:ape|aping)\s+(?:in|now)\b | \bbuy\s+now\b | \bnext\s+(?:100x|1000x|gem)\b
""")


def is_promo(text) -> bool:
    """True when a post is a call / shill / promo ("my call", "join my telegram", "31x", t.me links, vip or alpha groups, dm for promo)."""
    return bool(PROMO_RX.search(str(text or "")))


def is_placeholder_thesis(lines) -> bool:
    """True when a thesis says nothing: empty, the no-story / researching placeholder on line 1, or only placeholder / generic buying-flow lines.
    Accepts a list of lines or one string. A written thesis that is a placeholder must never replace a card's thesis."""
    if isinstance(lines, str):
        lines = [lines]
    ls = [" ".join(str(x or "").split()) for x in (lines or [])]
    ls = [x for x in ls if x]
    if not ls:
        return True
    if _PLACEHOLDER.match(ls[0]):
        return True
    return all(_PLACEHOLDER.match(x) or _GENERIC_FLOW.match(x) for x in ls)


_CHATTER = re.compile(r"(?i)\b(lol|lmao|rn|ngl|imo|tbh|idk|bro|bruh|wtf|omg|gonna|wanna|gotta|literally|maybe|gm|gn|fam|sir|vamp\w*)\b")


def _quotable(text: str) -> str | None:
    """A post's plain words when it is a real, readable, non-promo statement worth quoting; None otherwise."""
    raw = str(text or "")
    if is_promo(raw) or re.search(r"(?:\u2026|\.\.\.)\s*(?:https?://\S+)?\s*$", raw.strip()):      # a promo, or a post the feed cut off mid-thought, is never quoted
        return None
    clean = _post_clean(raw)
    if not clean or sum(ch.isascii() for ch in clean) < 0.9 * len(clean):
        return None
    if len(clean.split()) < 5 or len(_SHILL.findall(clean)) >= 2 or _SKIP_POST.search(clean) or _CHATTER.search(clean) or _HYPE.search(clean) or _BANNED.search(clean) or _MEME.search(clean) or re.search(r"(?i)\bmemes?\b", clean):
        return None
    if re.search(r"(?i)\b(?:wallet|seed phrase|private key|claim)\b.*\b(?:queue|spot|connect)\b", clean):
        return None
    return clean


def quote_line(ev: dict | None, name: str | None = None, sym: str | None = None, limit: int = 140) -> str | None:
    """One line quoting an actual X post tied to the coin ('"..." - @handle on x.'), used instead of the no-story line when the coin has a real, non-promo post.
    The coin's own account is never quoted. None when no such post exists."""
    ev = ev or {}
    own, own_handles = _own_words(name, sym), ev.get("own_handles")
    for q in x_posts(ev):
        if _is_own(q.get("handle") or "", own, own_handles, sym):
            continue
        clean = _quotable(q["text"])
        if not clean:
            continue
        txt = (_tidy(clean, limit + 40) or clean).lower().strip(" \"'\u201c\u201d")
        if len(txt) > limit:
            txt = txt[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-") + "\u2026"
        else:
            txt = txt.rstrip(" ,;:-")
        h = (q.get("handle") or "").lstrip("@").lower()
        return f'"{txt}" - @{h} on x.' if h else f'"{txt}" on x.'
    return None


def thesis_lines(name: str, sym: str, meta: dict | None, tagline: str | None, t: dict, dex: dict | None, rug: dict | None, conviction: str | None, strength: str,
                 confirmed: bool, fresh_post: bool, vm: dict, peers: list[dict], kill_levels: dict, ev: dict | None = None) -> list[str]:
    """Template fallback only: real-data lines, never a keyword-meta chatter story. A handwritten thesis overrides this later.

    If buys clearly exceed sells: "there's signs of real buying, N buys vs M sells in the last hour."
    Otherwise, when a real non-promo X post is tied to the coin: that post, quoted ('"..." - @handle on x.').
    Otherwise: "no clear story on x yet, it's just trading on momentum."
    The vamp is a card badge, never a thesis line."""
    def tidy(line: str) -> str:
        out = _lc_keep(line, [])
        out = re.sub(r"\s{2,}", " ", out).strip()
        out = re.sub(r"\s+([,.])", r"\1", out)
        if _BANNED.search(out):
            out = re.sub(r"\s{2,}", " ", _BANNED.sub("", out)).strip()
        return _trim(out, 220)

    lines = []
    signs = _buying_counts(t or {}, dex)
    if signs:
        lines.append(signs if signs.endswith(".") else signs + ".")
    # Adam hates "@handle posted about it on x.": the template never paraphrases it. With no buying line, a real non-promo X post is quoted;
    # the honest no-story line is only used when the coin has no such post.
    if not lines:
        q = quote_line(ev, name, sym)
        return [q] if q else [HONEST_LINE]
    return [x for x in (tidy(x) for x in lines) if x][:3]


def _buying_counts(t: dict | None, dex: dict | None = None) -> str | None:
    """'there's signs of real buying, N buys vs M sells in the last hour.' when buys clearly exceed sells. None otherwise."""
    t, dex = t or {}, dex or {}
    buys = t.get("buys_h1")
    sells = t.get("sells_h1")
    if buys is None:
        tx = (dex.get("txns") or {})
        buys, sells = tx.get("buys"), tx.get("sells")
    try:
        buys = int(buys) if buys is not None else None
        sells = int(sells) if sells is not None else None
    except (TypeError, ValueError):
        return None
    if buys is None or sells is None or sells < 0 or buys <= 0:
        return None
    if sells == 0 and buys >= 4:
        return f"there's signs of real buying, {buys} buys vs {sells} sells in the last hour"
    if sells > 0 and buys >= sells * 1.15:
        return f"there's signs of real buying, {buys} buys vs {sells} sells in the last hour"
    return None


def thesis(name: str, sym: str, meta: dict | None, tagline: str | None, t: dict, dex: dict | None, rug: dict | None, conviction: str | None, strength: str,
           confirmed: bool, fresh_post: bool, vm: dict, peers: list[dict], kill_levels: dict, ev: dict | None = None) -> str:
    """Joined thesis text (for alerts and back-compat). Built from thesis_lines; never mentions the vamp."""
    return _trim(" ".join(thesis_lines(name, sym, meta, tagline, t, dex, rug, conviction, strength, confirmed, fresh_post, vm, peers, kill_levels, ev)), 320)


def more_payload(sources=None, smart=None, junk_reasons=None) -> dict | None:
    """Extra details under a card thesis: posts, news, tracked wallets, safety notes. None when there is nothing to show. The vamp stays off this list (it is already a badge on the card)."""
    posts, news = [], []
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        kind, title, url, label = s.get("kind") or "", (s.get("title") or "").strip(), s.get("url"), (s.get("label") or "").strip()
        if kind in ("post", "watchlist") or (kind == "watch" and "x post" in label.lower()):
            handle = None
            m = re.search(r"@([A-Za-z0-9_]+)", label) or re.search(r"@([A-Za-z0-9_]+)", title)
            if m:
                handle = m.group(1)
            elif s.get("handle"):
                handle = str(s.get("handle")).lstrip("@")
            posts.append({"handle": handle, "text": title, "url": url, "label": label})
        elif kind == "news" and title:
            news.append({"title": title, "source": label or s.get("source"), "url": url})
    wallets = []
    if isinstance(smart, dict):
        for w in smart.get("wallets") or []:
            if not isinstance(w, dict):
                continue
            wallets.append({"address": w.get("address"), "label": w.get("label"), "action": w.get("action")})
    notes = [str(x) for x in (junk_reasons or []) if x]
    if not (posts or news or wallets or notes):
        return None
    out = {"has": True}
    if posts:
        out["posts"] = posts[:5]
    if news:
        out["news"] = news[:5]
    if wallets:
        out["wallets"] = wallets[:8]
    if notes:
        out["notes"] = notes
    return out


def compose(name: str, sym: str, meta: dict | None, t: dict, dex: dict | None, rug: dict | None, strength: str,
            vm: dict | None, peers: list[dict] | None, kill_levels: dict | None, ev: dict | None = None,
            jup: dict | None = None, enrich: dict | None = None, tagline: str | None = None,
            conviction: str | None = None, confirmed: bool = False, fresh_post: bool = False, researched: bool = True) -> dict:
    """Build the write-up fields the UI reads: thesis, thesis_lines, thesis_short, first. lead is always empty (Lead was removed).
    A coin that has not been researched yet shows "researching\u2026" instead of the no-story line."""
    lines = thesis_lines(name, sym, meta, tagline, t or {}, dex, rug, conviction, strength or "", confirmed, fresh_post, vm or {}, peers or [], kill_levels or {}, ev)
    if not researched and lines == [HONEST_LINE]:
        lines = [RESEARCHING_LINE]
    th = _trim(" ".join(lines), 320)
    short = thesis_short(th)
    return {"thesis": th, "thesis_short": short, "thesis_lines": lines, "lead": "", "first": short}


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
