import sys, os, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from scanner.store import Store
from scanner.paper import Ledger, FEE_PCT
from scanner.jupiter import swap_link, SOL_MINT


class FakeClient:
    """Deterministic price source standing in for CoinGecko in tests."""
    def __init__(self, prices): self.prices = dict(prices)
    def token_prices(self, addrs): return {a: self.prices[a] for a in addrs if a in self.prices}


TOK = "TokenMint1111111111111111111111111111111111"


def led(d):
    return Ledger(Store(os.path.join(d, "t.db")))


def test_open_usd_and_sol_sizing():
    with tempfile.TemporaryDirectory() as d:
        L, c = led(d), FakeClient({TOK: 0.002, SOL_MINT: 100.0})
        t = L.open(c, TOK, symbol="X", size_usd=50)
        assert t["entry_price"] == 0.002 and t["qty"] == 25000 and abs(t["size_sol"] - 0.5) < 1e-9
        t2 = L.open(c, TOK, size_sol=2)
        assert t2["size_usd"] == 200 and t2["status"] == "open"
        assert t["pnl_pct_net"] == -FEE_PCT                     # flat price -> only the assumed cost


def test_take_profit_stop_loss_and_marks():
    with tempfile.TemporaryDirectory() as d:
        L, c = led(d), FakeClient({TOK: 1.0, SOL_MINT: 100.0})
        tp = L.open(c, TOK, size_usd=100, tp_pct=50, sl_pct=20)
        c.prices[TOK] = 1.3; L.mark(c, 0)
        assert L.get(tp["id"])["status"] == "open" and L.get(tp["id"])["max_runup_pct"] == 30.0
        c.prices[TOK] = 1.6; L.mark(c, 0)
        t = L.get(tp["id"]); assert t["status"] == "closed" and t["exit_reason"].startswith("take-profit")
        assert t["pnl_pct_gross"] == 60.0 and t["pnl_usd_net"] == round(100 * (60 - FEE_PCT) / 100, 2)
        c.prices[TOK] = 1.0
        sl = L.open(c, TOK, size_usd=100, tp_pct=50, sl_pct=20)
        c.prices[TOK] = 0.75; L.mark(c, 0)
        s = L.get(sl["id"]); assert s["status"] == "closed" and s["exit_reason"].startswith("stop-loss") and s["max_drawdown_pct"] == -25.0
        assert L.summary()["closed"] == 2 and L.summary()["win_rate"] == 50.0


def test_validation_and_missing_price():
    with tempfile.TemporaryDirectory() as d:
        L, c = led(d), FakeClient({SOL_MINT: 100.0})
        for kw in ({"size_usd": 10, "size_sol": 1}, {}, {"size_usd": -5}, {"size_usd": 10, "sl_pct": 150}):
            try:
                L.open(FakeClient({TOK: 1, SOL_MINT: 100}), TOK, **kw); assert False, kw
            except ValueError:
                pass
        try:
            L.open(c, TOK, size_usd=10); assert False
        except RuntimeError:
            pass                                                 # no CoinGecko price -> refuse, never invent one
        t = L.open(FakeClient({TOK: 2.0, SOL_MINT: 100}), TOK, size_usd=10)
        L.close(t["id"], client=FakeClient({TOK: 3.0}))
        assert L.get(t["id"])["exit_reason"] == "manual" and L.get(t["id"])["exit_price"] == 3.0


def test_jupiter_link():
    assert swap_link(TOK) == f"https://jup.ag/swap/SOL-{TOK}"


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
