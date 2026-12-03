import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from scanner.scoring import score_pool
from scanner.narratives import detect, score_narratives


def pool(**kw):
    base = {"age_h": 3.0, "liq": 120_000, "fdv": 800_000, "token": "t", "symbol": "X", "name": "X",
            "vol": {"m5": 5e3, "m15": 20e3, "m30": 30e3, "h1": 60e3, "h6": 90e3, "h24": 90e3},
            "chg": {"m5": 2, "m15": 6, "m30": 10, "h1": 25, "h6": 40, "h24": 40},
            "buys": {"m5": 40, "m15": 150, "m30": 260, "h1": 500, "h6": 900, "h24": 900},
            "sells": {"m5": 20, "m15": 70, "m30": 130, "h1": 300, "h6": 600, "h24": 600},
            "buyers": {"m15": 90, "h1": 300, "h6": 500, "h24": 500}, "sellers": {"m15": 50, "h1": 200, "h6": 400, "h24": 400},
            "traders": {"m15": 130, "h1": 450, "h6": 800, "h24": 800}}
    base.update(kw)
    return base


def test_accelerating_young_pool_is_early():
    s = score_pool(pool())
    assert s["stage"] == "EARLY" and s["score"] > 55


def test_dump_is_flagged_and_scores_low():
    p = pool(chg={"m5": -10, "m15": -20, "m30": -30, "h1": -45, "h6": -50, "h24": -50},
             buys={"m5": 5, "m15": 20, "m30": 40, "h1": 100, "h6": 900, "h24": 900},
             sells={"m5": 40, "m15": 100, "m30": 200, "h1": 400, "h6": 600, "h24": 600})
    s = score_pool(p)
    assert "DUMPING" in s["flags"] and s["stage"] == "FADING" and s["score"] < 40


def test_low_liquidity_penalised():
    assert score_pool(pool(liq=4_000))["score"] < score_pool(pool())["score"] - 10


def test_vertical_move_is_extended_not_early():
    p = pool(chg={"m5": 5, "m15": 30, "m30": 80, "h1": 400, "h6": 900, "h24": 900})
    assert score_pool(p)["stage"] == "EXTENDED"


def test_narrative_grouping():
    rows = []
    for i, n in enumerate(["DogeKing", "Shiba Moon", "PEPE AI", "Omni"]):
        r = pool(token=f"t{i}", symbol=n, name=n); r["sig"] = score_pool(r); rows.append(r)
    g = detect(rows)
    assert len(g["Animal"]) == 3 and "Other / Unthemed" in g          # dog, shiba, pepe(+ai) are ONE Animal theme; Omni is unthemed
    assert sum(len(v) for v in g.values()) == 4                       # exactly one theme per coin
    top = score_narratives(g)
    assert top[0]["narrative"] == "Animal" and top[0]["members"] == 3
    assert next(n for n in top if n["narrative"] == "Other / Unthemed")["unthemed"] is True


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
