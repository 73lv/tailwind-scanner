"""Broad narrative THEMES. Every coin gets exactly ONE primary theme (a short, fixed list), decided deterministically from
its name/symbol keywords and its CoinGecko categories. Raw CoinGecko categories stay as a detail line; they are never
narratives of their own. No LLM, no external calls.

Scoring per coin:  +2 per distinct keyword found in "name + symbol"  (a word matching in both counts once)
                   +3 per mapped CoinGecko category (curated by CoinGecko, so it counts more than a name guess)
Highest points wins. Ties go to the earlier theme in THEME_ORDER (Animal first, so 'cat' / 'dog' always land on Animal).
A coin with no evidence goes to 'Other / Unthemed' (not a narrative: it is never ranked)."""
from __future__ import annotations
import re

VERSION = 3          # bump when keywords or mappings change: stored narrative history is then re-computed from stored signals
OTHER = "Other / Unthemed"
THEME_ORDER = ["Animal", "Tech / AI", "Politics / Celebrity", "Holiday / Seasonal", "Gaming / Anime", "Finance / DeFi", "Culture / Memes"]
ALL_THEMES = THEME_ORDER + [OTHER]

INFO = {
    "Animal": "cats, dogs, frogs and every other animal meta (incl. CoinGecko animal / cat / dog / doge / inu / pepe categories)",
    "Tech / AI": "AI, agents, infrastructure, DePIN, privacy and other tech",
    "Politics / Celebrity": "politicians, elections, celebrities and influencers",
    "Holiday / Seasonal": "Christmas, Halloween, New Year and other seasonal plays",
    "Gaming / Anime": "games, GameFi, anime and gaming characters",
    "Finance / DeFi": "DeFi, tokenized stocks / commodities, RWA, perps, staking, yield",
    "Culture / Memes": "internet culture, meme slang, food, space / sci-fi, religion and mysticism",
    OTHER: "no keyword or mapped category matched, so it is shown without a narrative",
}

# Words are matched on word boundaries. Words of 4+ letters also match as prefixes ('doge' -> DogeKing);
# short words need an exact word (optional plural s). A space inside a phrase matches an optional space.
WORDS = {
    "Animal": """cat dog doge dogs puppy pup shib shiba inu woof bonk wif hound cheems kitty kitten meow popcat mew neko tabby feline
        pepe frog kek toad ribbit hamster bear bull ape monkey penguin pengu duck fish whale goat capybara squirrel moo deng pig panda
        fox bird owl rat turtle shark horse wolf lion tiger chicken rabbit bunny snake dragon dino dinosaur cow sheep llama hippo""",
    "Tech / AI": """ai agi agent gpt grok claude llm bot neural robot robo sentient openai anthropic deepseek virtual terminal privacy zk depin node
        oracle infra infrastructure compute gpu data cloud cyber quantum tech code proof api dev layer protocol blockchain""",
    "Politics / Celebrity": """trump maga biden melania barron potus election vote elon musk doge?gov kamala vance kanye ye drake taylor
        swift snoop diddy messi ronaldo mrbeast kardashian oscar president senator epstein""",
    "Holiday / Seasonal": """santa xmas christmas noel claus grinch elf reindeer snowman snow winter holiday new?year halloween spooky
        pumpkin easter valentine thanksgiving cupid""",
    "Gaming / Anime": """game gaming gamefi pixel anime waifu chibi pokemon mario zelda minecraft roblox fortnite esport arcade gta""",
    "Finance / DeFi": """defi swap yield stake staking perp perps dex lending vault rwa stock stocks stonk stonks xstock tesla nvidia tsla
        nvda spy etf treasury gold oil bond bank finance fund capital loan lend securities buffett buffet kamino meteora jupiter raydium orca marinade jito""",
    "Culture / Memes": """wojak chad gigachad npc troll anon tiktok youtube instagram twitter rug rugged degen wagmi ngmi gm gn based sigma skibidi rizz brainrot meme memes lol fart poop
        pizza burger taco coffee cheese sushi bacon milk beer wine banana donut egg noodle
        god jesus allah buddha satan devil angel pray karma zen monk
        moon mars rocket space alien ufo galaxy cosmic star astro nasa""",
}


COMPOUND = "cat dog frog pepe doge sheep hippo"   # also match as the END of a longer name word (gigacat, swordcat, bulldog)


def _rx(words: str) -> re.Pattern:
    alts = []
    for w in words.split():
        w = w.replace("?", " ?") if "?" in w else w
        alts.append(rf"\b{w}" if len(w) >= 4 else rf"\b{w}s?\b")
    return re.compile("|".join(alts), re.I)


NAME_RX = {t: _rx(w) for t, w in WORDS.items()}
NAME_RX["Animal"] = re.compile(NAME_RX["Animal"].pattern + r"|\b\w+(?:" + "|".join(COMPOUND.split()) + r")s?\b", re.I)

# CoinGecko onchain category ids (or slugified names) -> theme. Launchpad / platform categories carry no theme.
CAT_RX = {
    "Animal": r"(^|-)(animal|animals|cat|cats|dog|dogs|doge|inu|shiba|pepe|frog|goat|chicken|bird|fish|whale|monkey|ape|panda|duck|penguin|hamster|capybara|bear|bull)($|-)",
    "Tech / AI": r"(^|-)(ai|agents|ai-agents|artificial-intelligence|depin|infrastructure|technology|tech|data|oracle|privacy|zk|compute|robotics|robot)($|-)",
    "Politics / Celebrity": r"(^|-)(donald-trump|trump|political|politifi|politics|celebrity|influencer|us-presidential-election-\d+|presidential)($|-)",
    "Holiday / Seasonal": r"(^|-)(christmas|holiday|halloween|easter|valentine|seasonal|new-year)($|-)",
    "Gaming / Anime": r"(^|-)(gaming|gamefi|game|games|pokemon-themed|metaverse|play-to-earn|esports|anime)($|-)",
    "Finance / DeFi": r"(^|-)(defi|perpetuals-platforms|commodities|stock-paired-tokens|prestocks|wall-street-bets|tokenized-stocks|rwa|stablecoins|lending|dex|yield|staking|lst)($|-)",
    "Culture / Memes": r"(^|-)(wojak|religion|emoji|astrology|ascii|space-themed|dark|deep-web|reddit|girl)($|-)",
}
CAT_RX = {t: re.compile(r) for t, r in CAT_RX.items()}
IGNORED_CATEGORY = re.compile(r"(launchpad|^pump-?fun$|^solana-|^meme(coin)?$|^bonk-fun$|^long-|something|someones-thing)")


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")


def category_theme(cat_id: str | None, name: str | None = None) -> str | None:
    """Theme for one CoinGecko category (id preferred, else the slugified name), or None if it carries no theme."""
    for k in (_slug(cat_id), _slug(name)):
        if not k or IGNORED_CATEGORY.search(k):
            continue
        for t in THEME_ORDER:
            if CAT_RX[t].search(k):
                return t
    return None


def classify(name: str | None, symbol: str | None, category_ids=None, category_names=None) -> dict:
    """-> {"theme", "scores": {theme: points}, "evidence": [str]} using only name/symbol and CoinGecko categories."""
    text = f"{name or ''} {symbol or ''}"
    pts: dict[str, int] = {}
    ev: dict[str, list[str]] = {}
    for t in THEME_ORDER:
        hits = sorted({m.group(0).lower() for m in NAME_RX[t].finditer(text)})
        if hits:
            pts[t] = 2 * len(hits) + 2 * sum(1 for h in hits if " " in h)        # a matched phrase ('doge gov') counts double
            ev[t] = [f"name word “{h}”" for h in hits[:3]]
    ids, names = list(category_ids or []), list(category_names or [])
    for i in range(max(len(ids), len(names))):                     # ids and names are parallel lists; the id is matched first
        t = category_theme(ids[i] if i < len(ids) else None, names[i] if i < len(names) else None)
        if t:
            pts[t] = pts.get(t, 0) + 3
            ev.setdefault(t, []).append(f"CoinGecko category {names[i] if i < len(names) else ids[i]}")
    if not pts:
        return {"theme": OTHER, "scores": {}, "evidence": []}
    best = max(THEME_ORDER, key=lambda t: (pts.get(t, 0), -THEME_ORDER.index(t)))
    return {"theme": best, "scores": pts, "evidence": ev[best]}


def assign(rows: list[dict]) -> None:
    """Set r['theme'], r['themes'] (== [theme], kept for older consumers) and r['theme_evidence'] on scanner rows."""
    for r in rows:
        e = r.get("enrich") or {}
        c = classify(r.get("name"), r.get("symbol"), e.get("category_ids"), e.get("categories"))
        r["theme"], r["themes"], r["theme_evidence"] = c["theme"], [c["theme"]], c["evidence"]
