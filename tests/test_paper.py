import json
import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd

from scanner import paper

ET = ZoneInfo("America/New_York")
NOW = dt.datetime(2026, 12, 15, 10, 5, tzinfo=ET)


class FakeChain:
    """One ticker, one expiry; the test sets bid/ask per strike."""
    def __init__(self, quotes, expiry="2026-12-24"):
        self.quotes, self.expiry = quotes, expiry

    def chain(self, sym, expiry):
        rows = [{"contractSymbol": f"{sym}C{k:g}", "strike": k, "bid": b, "ask": a, "lastPrice": (a + b) / 2,
                 "openInterest": 2000, "volume": 100, "impliedVolatility": 0.4} for k, (b, a) in self.quotes.items()]
        df = pd.DataFrame(rows)
        return df, df.assign(contractSymbol=df["contractSymbol"].str.replace("C", "P"))

    def live_prices(self, syms):
        return {s: (101.0, NOW.isoformat()) for s in syms}


def results(status="triggered", earnings=False, price=101.0):
    return {"scans": {"breakout": {"side": "call", "hits": [{
        "ticker": "ABC", "status": status, "earnings_before_exp": earnings,
        "metrics": {"price": 100.0}, "live": {"price": price},
        "contracts": [{"expiry": "2026-12-24"}]}]},
        "pullback": {"side": "call", "hits": []}, "breakdown": {"side": "put", "hits": []}}}


def settings(**kw):
    return {**paper.DEFAULTS, "enabled": True, **kw}


def run(prov, res, mode, now, s, path):
    return paper.step(prov, res, mode, now, s, str(path))


def test_entry_fills_at_ask_within_budget(tmp_path):
    prov = FakeChain({100: (2.00, 2.10), 105: (0.90, 0.95)})
    st = run(prov, results(), "open", NOW, settings(), tmp_path / "p.json")
    assert len(st["positions"]) == 1
    p = st["positions"][0]
    assert p["strike"] == 100 and p["entry_price"] == 2.10       # ATM is nearest to 101; tighter spread wins
    assert p["qty"] == 2 and round(st["cash"], 2) == round(10000 - 2 * 210.03, 2)


def test_no_entry_when_off_or_earnings_or_not_triggered(tmp_path):
    prov = FakeChain({100: (2.00, 2.10)})
    assert not run(prov, results(), "open", NOW, settings(enabled=False), tmp_path / "a.json")["positions"]
    assert not run(prov, results(earnings=True), "open", NOW, settings(), tmp_path / "b.json")["positions"]
    assert not run(prov, results(status="ready"), "open", NOW, settings(), tmp_path / "c.json")["positions"]
    assert not run(prov, results(), "close", NOW, settings(), tmp_path / "d.json")["positions"]


def test_take_profit_and_stop(tmp_path):
    path = tmp_path / "p.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path)
    later = NOW + dt.timedelta(hours=2)
    st = run(FakeChain({100: (3.20, 3.30)}), results(status="gapped"), "monitor", later, settings(), path)
    assert not st["positions"] and st["closed"][0]["reason"].startswith("target")
    assert st["closed"][0]["pnl"] > 0
    path2 = tmp_path / "q.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path2)
    st = run(FakeChain({100: (1.30, 1.40)}), results(status="ready"), "monitor", later, settings(), path2)
    assert st["closed"][0]["reason"].startswith("stop") and st["closed"][0]["pnl"] < 0


def test_close_run_marks_but_never_exits(tmp_path):
    path = tmp_path / "p.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path)
    st = run(FakeChain({100: (4.00, 4.20)}), results(), "close", NOW + dt.timedelta(hours=6), settings(), path)
    assert len(st["positions"]) == 1 and st["positions"][0]["mark"] == 4.10


def test_time_exit_invalid_exit_and_expiry(tmp_path):
    path = tmp_path / "p.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path)
    near = dt.datetime(2026, 12, 22, 10, 5, tzinfo=ET)   # 2 days left
    st = run(FakeChain({100: (2.05, 2.15)}), results(status="ready"), "monitor", near, settings(), path)
    assert st["closed"][0]["reason"] == "2 days to expiry"

    path2 = tmp_path / "q.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path2)
    st = run(FakeChain({100: (1.90, 2.00)}), results(status="invalid"), "monitor", NOW + dt.timedelta(hours=1), settings(), path2)
    assert st["closed"][0]["reason"] == "setup turned invalid"

    path3 = tmp_path / "r.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(exit_dte=0), path3)
    after = dt.datetime(2026, 12, 28, 10, 5, tzinfo=ET)
    st = run(FakeChain({}), results(status="ready"), "close", after, settings(exit_dte=0), path3)
    assert st["closed"][0]["reason"] == "expired" and st["closed"][0]["exit_price"] == 1.0   # 101 - 100 intrinsic


def test_off_keeps_managing_open_positions(tmp_path):
    path = tmp_path / "p.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path)
    st = run(FakeChain({100: (3.50, 3.60)}), results(), "monitor", NOW + dt.timedelta(hours=1), settings(enabled=False), path)
    assert st["closed"] and not st["positions"]


def test_toggle(tmp_path):
    sp, stp = tmp_path / "s.json", tmp_path / "st.json"
    paper.toggle("on", str(sp), str(stp))
    assert paper.load_settings(str(sp))["enabled"]
    paper.toggle("reset", str(sp), str(stp))
    st = paper.load_state(paper.load_settings(str(sp)), str(stp))
    assert st["cash"] == 10000 and not st["positions"]
    paper.toggle("off", str(sp), str(stp))
    assert not paper.load_settings(str(sp))["enabled"]


def test_no_reentry_during_cooldown(tmp_path):
    path = tmp_path / "p.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path)
    st = run(FakeChain({100: (3.50, 3.60)}), results(), "monitor", NOW + dt.timedelta(hours=1), settings(), path)
    assert st["closed"] and not st["positions"]   # sold, and the same trigger does not buy it back


def test_claude_checkin_closes_at_bid_only_in_market_hours(tmp_path, monkeypatch):
    from scanner import checkin
    path = tmp_path / "p.json"
    st = run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path)
    pid = str(st["positions"][0]["id"])
    monkeypatch.setattr(checkin, "ask", lambda items: {pid: {"action": "close", "confidence": 0.8, "reason": "Stalling at the level."}})
    after_close = NOW.replace(hour=17)
    st = paper.step(FakeChain({100: (2.40, 2.50)}), results(status="triggered"), "monitor", after_close, settings(), str(path), checkin=True)
    assert st["positions"] and not st["positions"][0]["claude"]["acted"]            # market closed: advice only
    later = NOW + dt.timedelta(hours=1)
    st = paper.step(FakeChain({100: (2.40, 2.50)}), results(status="triggered"), "monitor", later, settings(), str(path), checkin=True)
    c = st["closed"][0]
    assert c["exit_price"] == 2.40 and c["reason"].startswith("Claude check-in") and st["shadows"]


def test_weekend_hold_is_scored_against_selling_friday(tmp_path):
    path = tmp_path / "p.json"
    fri = dt.datetime(2026, 12, 18, 15, 50, tzinfo=NOW.tzinfo)
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", fri.replace(hour=10), settings(), path)
    run(FakeChain({100: (2.40, 2.50)}), results(status="ready"), "monitor", fri, settings(), path)        # Friday's last bid 2.40
    mon = dt.datetime(2026, 12, 21, 10, 0, tzinfo=NOW.tzinfo)
    st = run(FakeChain({100: (2.20, 2.30)}), results(status="ready"), "monitor", mon, settings(), path)  # opens lower
    w = st["positions"][0]["weekend_holds"][0]
    assert w["calendar_days"] == 3 and w["gap_change_usd"] == round(-0.20 * 100 * 2, 2)
    st = run(FakeChain({100: (3.20, 3.30)}), results(status="ready"), "monitor", mon.replace(hour=11), settings(), path)
    rows = [json.loads(l) for l in open(tmp_path / "logs" / "options_weekend.jsonl")]
    assert [r["kind"] for r in rows] == ["gap", "result"]
    assert rows[1]["hold_edge"] == round(st["closed"][0]["pnl"] - w["pnl_if_sold_before"], 2) and rows[1]["hold_edge"] > 0


def test_paper_summary_day_pl():
    from scanner import tradelog as TL
    ET = NOW.tzinfo
    st = {"starting_cash": 10000.0, "settings": {"enabled": True}, "positions": [{}],
          "equity": [{"t": "2026-12-18T15:55:00-05:00", "equity": 10100.0}, {"t": "2026-12-21T10:00:00-05:00", "equity": 10150.0}]}
    s = TL.paper_summary(st, 10180.0, dt.datetime(2026, 12, 21, 11, 0, tzinfo=ET))
    assert s["pl"] == 180.0 and s["day_pl"] == 80.0 and s["open"] == 1 and s["on"]
    assert TL.paper_summary({"starting_cash": 10000.0, "equity": []}, 10010.0, dt.datetime(2026, 12, 21, 11, 0, tzinfo=ET))["day_pl"] == 10.0


def test_zero_bid_and_ask_keeps_the_last_real_quote(tmp_path):
    path = tmp_path / "p.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path)
    early = dt.datetime(2026, 12, 16, 8, 34, tzinfo=ET)          # before the open: Yahoo sends 0 / 0
    st = run(FakeChain({100: (0.0, 0.0)}), results(status="ready"), "premarket", early, settings(), path)
    p = st["positions"][0]
    assert (p["bid"], p["ask"]) == (2.00, 2.10) and p["mark"] > 0 and p["quote_missing_at"]
    facts = paper._checkin_facts(st, results(status="ready"), settings(), early)
    f = next(iter(facts.values()))
    assert f["exit_now"] == 2.00 and f["quote_note"] and f["market_open_now"] is False
    st = run(FakeChain({100: (2.20, 2.30)}), results(status="ready"), "monitor", early.replace(hour=10), settings(), path)
    assert st["positions"][0]["bid"] == 2.20 and "quote_missing_at" not in st["positions"][0]


def test_no_exits_after_an_early_close(tmp_path):
    path = tmp_path / "p.json"
    run(FakeChain({100: (2.00, 2.10)}), results(), "open", NOW, settings(), path)
    eve = dt.datetime(2026, 12, 18, 11, 0, tzinfo=ET).replace(day=24, hour=13, minute=30)   # 1 PM close on Dec 24
    st = run(FakeChain({100: (3.50, 3.60)}), results(status="ready"), "monitor", eve, settings(), path)
    assert st["positions"] and not st["closed"]                     # a stale quote past the target doesn't sell
