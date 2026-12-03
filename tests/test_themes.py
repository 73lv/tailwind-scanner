import sys, os, json, tempfile
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner.themes import classify, category_theme, assign, ALL_THEMES, OTHER, THEME_ORDER, VERSION
from scanner.store import Store
from scanner.scoring import score_pool
from scanner.narratives import detect, score_narratives
from test_scoring import pool


def theme(name, sym="X", ids=None):
    return classify(name, sym, ids)["theme"]


def test_small_fixed_theme_list():
    assert THEME_ORDER == ["Animal", "Tech / AI", "Politics / Celebrity", "Gaming", "Finance / DeFi", "Viral"] and len(ALL_THEMES) == 7 and ALL_THEMES[-1] == OTHER
    assert not {"Holiday / Seasonal", "Culture / Memes", "Gaming / Anime"} & set(ALL_THEMES)      # removed / renamed in v4


def test_cats_dogs_frogs_and_all_animals_are_one_animal_theme():
    for n in ("Encrypted Cat", "DogeKing", "Shiba Moon", "PEPE", "Penguin Pete", "Gigacat", "Super Inu", "Capybara", "Bonk", "The Black Bull"):
        assert theme(n) == "Animal", n
    assert theme("Omni", ids=["animal"]) == "Animal" and theme("Omni", ids=["cat"]) == "Animal" and theme("X", ids=["doge"]) == "Animal"
    assert theme("Catalog") == OTHER and theme("Advocate") == OTHER                    # 'cat' must be a real word / compound ending


def test_other_themes_and_ties():
    assert theme("Grokia") == "Tech / AI" and theme("Nexchain Ai") == "Tech / AI" and theme("X", ids=["ai-agents"]) == "Tech / AI"
    assert theme("Santa Claudia") == OTHER and theme("Happy New Year 2027") == OTHER and theme("Santa Trump") == "Politics / Celebrity"   # Holiday theme is gone: best remaining theme or Other
    assert theme("OFFICIAL TRUMP") == "Politics / Celebrity" and theme("MrBeast") == "Politics / Celebrity"
    assert theme("GTA 6 Intel") == "Gaming" and theme("Pokemon Go") == "Gaming" and theme("Minecraft Pepe") == "Animal"
    assert theme("Anime Girl") == OTHER and theme("Waifu Chibi") == OTHER and theme("X", ids=["anime"]) == OTHER      # anime-only is unthemed unless clearly gaming
    assert theme("Helius Staked SOL") == "Finance / DeFi" and theme("SpaceX xStock") == "Finance / DeFi"                # xstock beats 'space'
    assert theme("ONE MEME") == OTHER and theme("Pizza Moon") == OTHER and theme("Wojak Chad") == OTHER           # Culture / Memes is gone
    assert theme("Santa Cat") == "Animal" and theme("Trump Cat") == "Animal"                                            # tie -> earlier theme (Animal)
    assert theme("Doge Gov") == "Politics / Celebrity"                                                                    # a phrase counts double
    assert theme("Omni") == OTHER and classify("Omni", "OMNI")["evidence"] == []


def test_category_evidence_outweighs_one_name_word():
    c = classify("Trump Thing", "TT", ["animal"], ["Animal"])
    assert c["theme"] == "Animal" and any("CoinGecko category Animal" in e for e in c["evidence"])
    assert theme("Omni", ids=["pump-fun", "ansem-launchpad", "solana-meme"]) == OTHER      # generic / launchpad categories carry no theme
    assert category_theme("us-presidential-election-2024") == "Politics / Celebrity" and category_theme("defi") == "Finance / DeFi"
    assert category_theme("pokemon-themed") == "Gaming" and category_theme("x", "Space Themed") is None and category_theme("christmas") is None
    assert category_theme("pump-fun") is None and category_theme("metadao-launchpad") is None


def test_one_theme_per_coin_and_theme_level_stats():
    rows = []
    for i, n in enumerate(["Cat A", "Dog B", "Frog C", "Grokia", "Omni", "Santa Z"]):
        r = pool(token=f"t{i}", symbol=n, name=n); r["sig"] = score_pool(r); rows.append(r)
    assign(rows)
    assert all(len(r["themes"]) == 1 and r["theme"] == r["themes"][0] for r in rows)
    narr = score_narratives(detect(rows))
    byname = {n["narrative"]: n for n in narr}
    assert byname["Animal"]["members"] == 3 and byname["Tech / AI"]["members"] == 1 and byname[OTHER]["members"] == 2
    assert byname[OTHER]["unthemed"] and not byname["Animal"]["unthemed"]
    assert sum(n["members"] for n in narr) == 6


def test_old_scans_are_remapped_so_velocity_works():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "t.db")
        st = Store(path)
        now = datetime.now(timezone.utc)
        for mins, bump in ((31, 0), (0, 12)):
            rows = []
            for i, n in enumerate(["Cat A", "Dog B", "Omni"]):
                r = pool(token=f"t{i}", symbol=n, name=n, pool="p", price_usd=1.0, url="u"); r["sig"] = score_pool(r)
                r["sig"]["score"] += bump if i < 2 else 0
                r["themes"] = ["Cats"] if i == 0 else (["Dogs"] if i == 1 else [])      # old-style stored themes
                rows.append(r)
            old = [{"narrative": "Cats", "score": 50.0 + bump, "members": 1, "vol_h1": 1e5, "vol_accel": 1.0, "early_share": 1.0, "top": [], "tokens": []},
                   {"narrative": "Dogs", "score": 45.0, "members": 1, "vol_h1": 1e5, "vol_accel": 1.0, "early_share": 1.0, "top": [], "tokens": []}]
            st.save_scan(now - timedelta(minutes=mins), "coingecko-pro", rows, old, [], 1)
        st.db.execute("PRAGMA user_version=0"); st.db.commit(); st.db.close()
        st2 = Store(path)                                                              # re-open: narratives are recomputed as themes
        names = {r[0] for r in st2.db.execute("SELECT name FROM narratives")}
        assert names == {"Animal", OTHER} and st2.db.execute("PRAGMA user_version").fetchone()[0] == VERSION
        assert st2.db.execute("SELECT COUNT(*) FROM narratives_v1").fetchone()[0] == 4                 # originals kept
        a = {"narrative": "Animal", "score": 0, "members": 2, "vol_h1": 0}
        latest = st2.db.execute("SELECT score, members, vol_h1 FROM narratives WHERE name='Animal' ORDER BY scan_id DESC").fetchone()
        a.update(score=latest[0], vol_h1=latest[2])
        st2.narrative_velocity(now, [a], 30)
        assert a["velocity"] and not a["velocity"]["new"] and abs(a["velocity"]["score_delta"] - 6.0) < 1.5 and a["velocity"]["label"] == "RISING"
        st3 = Store(path)                                                              # idempotent: no second remap
        assert st3.db.execute("SELECT COUNT(*) FROM narratives").fetchone()[0] == st2.db.execute("SELECT COUNT(*) FROM narratives").fetchone()[0]


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)


def test_v4_migration_remaps_old_themes_and_alert_rows():
    """A DB written under themes v3 (Holiday / Culture / 'Gaming / Anime') is migrated on open: narratives are recomputed, alert rows renamed or re-classified."""
    import json as _j
    from scanner import alerts as A
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "t.db")
        st = Store(path)
        now = datetime.now(timezone.utc)
        rows = []
        for i, n in enumerate(["Santa Trump", "Pizza Moon", "Game Boy", "Cat A"]):
            r = pool(token=f"t{i}", symbol=n.split()[0], name=n, pool="p", price_usd=1.0, url="u"); r["sig"] = score_pool(r); rows.append(r)
        st.save_scan(now, "coingecko-pro", rows, [], [], 1)
        A.ensure_schema(st.db)
        ins = lambda tr, tok, th, status: st.db.execute("INSERT INTO alerts(ts,trigger,token,symbol,theme,score,conviction,status,channels,rendered,card) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                                        (now.isoformat(), tr, tok, "S", th, 60, "MEDIUM", status, "{}", "{}", "{}"))
        ins("new_cross", "t0", "Holiday / Seasonal", "dry_run"); ins("new_cross", "t1", "Culture / Memes", "dry_run"); ins("new_cross", "t2", "Gaming / Anime", "dry_run")
        ins("theme_rising", "", "Holiday / Seasonal", "dry_run"); ins("theme_rising", "", "Holiday / Seasonal", "sent")
        st.db.execute("INSERT INTO alert_theme VALUES('Gaming / Anime','RISING',1)"); st.db.execute("INSERT INTO alert_theme VALUES('Culture / Memes','RISING',1)")
        st.db.execute("PRAGMA user_version=3"); st.db.commit(); st.db.close()
        s2 = Store(path)
        got = {(t, tr): th for t, tr, th in s2.db.execute("SELECT token, trigger, theme FROM alerts WHERE token<>''")}
        assert got[("t0", "new_cross")] == "Politics / Celebrity" and got[("t1", "new_cross")] == OTHER and got[("t2", "new_cross")] == "Gaming"
        left = s2.db.execute("SELECT status FROM alerts WHERE trigger='theme_rising'").fetchall()
        assert left == [("sent",)]                                                          # the dry-run preview of a removed theme is dropped, the sent one stays
        assert [r[0] for r in s2.db.execute("SELECT theme FROM alert_theme")] == ["Gaming"]
