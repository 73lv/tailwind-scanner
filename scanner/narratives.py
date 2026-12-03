"""Group tokens into narratives: curated themes + dynamically-detected shared words."""
from __future__ import annotations
import re
from collections import defaultdict

THEMES = {
    "AI / agents": r"\b(ai|agi|agent|agents|gpt|grok|claude|llm|bot|neural|robot|robo|sentient|openai|deepseek|virtual|terminal)\b",
    "Dogs": r"\b(dog|doge|dogs|puppy|pup|shib|shiba|inu|woof|bonk|wif|hound|cheems)\b",
    "Cats": r"\b(cat|cats|kitty|kitten|meow|popcat|mew|neko|tabby)\b",
    "Frogs / Pepe": r"\b(pepe|frog|frogs|kek|toad|ribbit)\b",
    "Politics / Trump": r"\b(trump|maga|biden|melania|barron|potus|election|vote|elon|musk|doge ?gov|kamala|vance)\b",
    "Celebrity / culture": r"\b(kanye|ye|drake|taylor|swift|snoop|diddy|messi|ronaldo|mrbeast|kardashian|oscar)\b",
    "Animals (other)": r"\b(hamster|bear|bull|ape|monkey|penguin|pengu|duck|fish|whale|goat|capybara|squirrel|moo|deng|pig|panda|fox|bird|owl|rat|turtle|shark)\b",
    "Food / drinks": r"\b(pizza|burger|taco|coffee|cheese|sushi|bacon|milk|beer|wine|banana|donut|egg|noodle)\b",
    "Gaming / anime": r"\b(game|gaming|pixel|anime|waifu|chibi|pokemon|mario|zelda|minecraft|roblox|fortnite|npc)\b",
    "Space / sci-fi": r"\b(moon|mars|rocket|space|alien|ufo|galaxy|cosmic|star|astro|nasa)\b",
    "Religion / mystic": r"\b(god|jesus|allah|buddha|satan|devil|angel|pray|karma|zen|monk)\b",
    "Memes / degen slang": r"\b(wojak|chad|gigachad|npc|rug|rugged|degen|wagmi|ngmi|gm|gn|based|sigma|skibidi|rizz|brainrot|meme|memes)\b",
    "Tech / privacy / DeFi": r"\b(privacy|zk|dex|defi|swap|yield|stake|perp|perps|oracle|rwa|depin|node)\b",
    "Tokenized stocks / RWA": r"\b(stock|stonk|stonks|tesla|nvidia|apple|spy|etf|treasury|gold|oil|tsla|nvda)\b",
}
def _loosen(rx: str) -> str:
    """Words >= 4 chars match as prefixes ('DogeKing' -> doge); short words need exact boundaries."""
    words = rx[3:-3].split("|")
    return "|".join([rf"\b{w}" if len(w) >= 4 else rf"\b{w}\b" for w in words])


THEMES = {k: _loosen(v) for k, v in THEMES.items()}
STOP = set("""the and for coin token sol solana of to in on a an is it my your our pump fun inu coin coins
official new usd usdc wrapped meme memecoin the2 lol super mini baby big little""".split())


def tokenize(text: str):
    return [w for w in re.findall(r"[a-z0-9]{3,12}\b", text.lower())
            if w not in STOP and not re.search(r"\d", w)]


def detect(rows: list[dict], min_members=2):
    """Return {narrative: [rows]}. A row may belong to multiple themes; dynamic words are kept only
    when they appear in >= min_members distinct tokens."""
    groups: dict[str, list[dict]] = defaultdict(list)
    word_members: dict[str, set] = defaultdict(set)
    for r in rows:
        text = f"{r['name']} {r['symbol']}"
        matched = False
        for theme, rx in THEMES.items():
            if re.search(rx, text.lower()):
                groups[theme].append(r)
                matched = True
        r["themes"] = [t for t in THEMES if r in groups[t]]
        for w in set(tokenize(text)):
            word_members[w].add(r["token"])
    for r in rows:                                   # real CoinGecko categories (Analyst token info)
        for cat in r.get("cg_categories", []):
            groups[f"CG: {cat}"].append(r)
            r.setdefault("themes", []).append(f"CG: {cat}")
    by_token = {r["token"]: r for r in rows}
    for w, toks in word_members.items():
        if len(toks) >= min_members and not any(re.search(rx, w) for rx in THEMES.values()):
            members = [by_token[t] for t in toks]
            groups[f"“{w}” cluster"] = members
            for m in members:
                m.setdefault("themes", []).append(f"“{w}” cluster")
    # merge dynamic clusters that have exactly the same members (e.g. shared description words)
    seen: dict[frozenset, str] = {}
    merged: dict[str, list[dict]] = {}
    for k, v in groups.items():
        key = frozenset(r["token"] for r in v)
        if key in seen and k.endswith("cluster"):
            old = seen[key]
            if old.endswith("cluster"):
                merged[old + " / " + k.replace(" cluster", "")] = merged.pop(old)
                seen[key] = old + " / " + k.replace(" cluster", "")
            continue
        seen[key] = k
        merged[k] = v
    return merged


def score_narratives(groups: dict[str, list[dict]], prev: dict | None = None, min_members=2):
    out = []
    total_h1 = sum(r["vol"]["h1"] for rs in groups.values() for r in {x["token"]: x for x in rs}.values()) or 1
    for name, rows in groups.items():
        rows = list({r["token"]: r for r in rows}.values())
        if len(rows) < min_members:
            continue
        rows.sort(key=lambda r: r["sig"]["score"], reverse=True)
        top3 = [r["sig"]["score"] for r in rows[:3]]
        quality = sum(top3) / len(top3)
        breadth = min(len(rows), 6) / 6
        vol_h1 = sum(r["vol"]["h1"] for r in rows)
        vol_m15_rate = sum(r["vol"]["m15"] for r in rows) * 4
        accel = vol_m15_rate / max(vol_h1, 1)
        early_share = sum(1 for r in rows if r["sig"]["stage"] in ("EARLY", "BUILDING")) / len(rows)
        score = 0.5 * quality + 25 * breadth + 15 * min(accel / 2, 1) + 10 * early_share
        delta = None
        if prev and name in prev:
            p = prev[name]
            delta = {"members": len(rows) - p["members"],
                     "vol_h1_pct": round(100 * (vol_h1 - p["vol_h1"]) / max(p["vol_h1"], 1), 1)}
        out.append({"narrative": name, "score": round(min(score, 100), 1), "members": len(rows),
                    "vol_h1": vol_h1, "vol_accel": round(accel, 2), "early_share": round(early_share, 2),
                    "share_of_volume": round(100 * vol_h1 / total_h1, 1), "delta_vs_last_scan": delta,
                    "top": [(r["symbol"], r["sig"]["score"], r["sig"]["stage"]) for r in rows[:5]],
                    "tokens": [{"token": r["token"], "symbol": r["symbol"], "score": r["sig"]["score"],
                                "stage": r["sig"]["stage"]} for r in rows[:12]]})
    out.sort(key=lambda n: n["score"], reverse=True)
    return out
