import datetime as dt

import numpy as np
import pandas as pd

from scanner import contracts as K
from scanner import setups
from scanner.indicators import rsi, snapshot
from scanner import config as C


def metrics(**kw):
    m = dict(price=100, sma20=99, sma50=95, rsi=60, bb_rank=10, dist_high_pct=1.5,
             dist_low_pct=8, dist_sma20_pct=1.0, avg_volume=5e6, vol_ratio=1.3)
    m.update(kw)
    return m


def test_breakout_pass_and_each_rule_fails():
    assert setups.breakout(metrics())[0]
    for bad in [dict(price=9), dict(avg_volume=9e5), dict(sma50=101), dict(dist_high_pct=3.5),
                dict(dist_high_pct=-0.5), dict(bb_rank=60), dict(vol_ratio=0.9), dict(rsi=77), dict(rsi=48)]:
        assert not setups.breakout(metrics(**bad))[0], bad


def test_pullback():
    m = metrics(rsi=45, vol_ratio=0.8, dist_sma20_pct=-1.2)
    assert setups.pullback(m)[0]
    assert not setups.pullback({**m, "rsi": 57})[0]
    assert not setups.pullback({**m, "vol_ratio": 1.2})[0]
    assert not setups.pullback({**m, "dist_sma20_pct": 3.0})[0]


def test_breakdown_mirror():
    m = metrics(sma50=110, rsi=38, dist_low_pct=2.0)
    assert setups.breakdown(m)[0]
    assert not setups.breakdown({**m, "sma50": 90})[0]
    assert not setups.breakdown({**m, "rsi": 52})[0]


def test_rsi_bounds():
    up = pd.Series(np.linspace(10, 50, 60))
    assert rsi(up).iloc[-1] == 100
    noisy = pd.Series(100 + np.random.default_rng(0).normal(0, 1, 300).cumsum())
    r = rsi(noisy).dropna()
    assert ((r >= 0) & (r <= 100)).all()


def test_snapshot_prior_high_excludes_today():
    idx = pd.bdate_range("2026-01-01", periods=120)
    close = pd.Series(np.full(120, 100.0), index=idx)
    df = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 2e6})
    df.iloc[-1, df.columns.get_loc("High")] = 150  # today's spike must not count
    m = snapshot(df, C.INDICATORS)
    assert m["high20"] == 101


def test_strike_picking():
    strikes = [95, 97.5, 100, 102.5, 105]
    assert K.pick_strikes(strikes, 100.6, "call") == [100, 102.5]
    assert K.pick_strikes(strikes, 100.6, "put") == [100, 97.5]


def test_expiry_window_and_weeklies():
    today = dt.date(2026, 12, 15)
    exps = ["2026-12-18", "2026-12-24", "2026-12-31", "2027-01-15"]
    assert K.target_expirations(exps, today) == [("2026-12-24", 9)]
    assert K.has_weeklies(exps, today)
    assert not K.has_weeklies(["2027-01-15", "2027-02-19"], today)


def test_contract_filters_and_earnings_flag():
    df = pd.DataFrame([
        {"contractSymbol": "A", "strike": 100, "bid": 1.00, "ask": 1.05, "openInterest": 900, "volume": 5, "impliedVolatility": .4},
        {"contractSymbol": "B", "strike": 102.5, "bid": 0.50, "ask": 0.70, "openInterest": 900, "volume": 5, "impliedVolatility": .4},
        {"contractSymbol": "C", "strike": 105, "bid": 0.30, "ask": 0.31, "openInterest": 50, "volume": 5, "impliedVolatility": .4},
        {"contractSymbol": "D", "strike": 107.5, "bid": 0, "ask": 0, "openInterest": 900, "volume": 5, "impliedVolatility": .4},
    ])
    exp = dt.date(2026, 12, 24)
    rows = K.evaluate(df, [100, 102.5, 105, 107.5], "call", "2026-12-24", 9, dt.date(2026, 12, 20), exp)
    assert [r["passes"] for r in rows] == [True, False, False, False]
    assert all(r["earnings_before_exp"] for r in rows)
    rows = K.evaluate(df, [100], "call", "2026-12-24", 9, dt.date(2027, 1, 20), exp)
    assert not rows[0]["earnings_before_exp"]


# ---- run modes / watchlist status ----
from zoneinfo import ZoneInfo

from scanner import watch as W
from scanner.run import finished_bars

ET = ZoneInfo("America/New_York")


def at(h, m, day=15):
    return dt.datetime(2026, 12, day, h, m, tzinfo=ET)  # Tue Dec 15 2026


def test_resolve_mode_windows():
    assert W.resolve_mode(at(8, 0)) is None
    assert W.resolve_mode(at(9, 0)) == "premarket"
    assert W.resolve_mode(at(9, 35)) is None
    assert W.resolve_mode(at(10, 5)) == "open"
    assert W.resolve_mode(at(15, 20)) == "open"
    assert W.resolve_mode(at(16, 20)) == "close"
    assert W.resolve_mode(at(17, 20)) == "close"
    assert W.resolve_mode(at(10, 5, day=19)) is None  # Saturday


def test_cron_times_map_to_one_mode_each_for_est_and_edt():
    utc = ZoneInfo("UTC")
    for month, day in [(1, 13), (7, 14)]:  # a winter and a summer Tuesday
        modes = []
        for h, m in [(13, 5), (14, 5), (15, 5), (20, 20), (21, 20)]:
            t = dt.datetime(2026, month, day, h, m, tzinfo=utc).astimezone(ET)
            modes.append(W.resolve_mode(t))
        assert "premarket" in modes and "open" in modes and "close" in modes, (month, modes)


def test_next_weekday():
    assert W.next_weekday(dt.date(2026, 12, 18)) == dt.date(2026, 12, 21)  # Fri -> Mon


def test_status_breakout():
    m = metrics(next_high20=105, sma50=95)
    assert W.status("breakout", m, 103)[0] == "ready"
    assert W.status("breakout", m, 106)[0] == "triggered"
    assert W.status("breakout", m, 108)[0] == "triggered"      # 3% chase window (loose-2)
    assert W.status("breakout", m, 109)[0] == "gapped"
    assert W.status("breakout", m, 94)[0] == "invalid"


def test_status_breakdown():
    m = metrics(next_low20=95, sma50=105)
    assert W.status("breakdown", m, 97)[0] == "ready"
    assert W.status("breakdown", m, 94)[0] == "triggered"
    assert W.status("breakdown", m, 92)[0] == "gapped"
    assert W.status("breakdown", m, 106)[0] == "invalid"


def test_status_pullback():
    m = metrics(sma20=100, sma50=95)
    assert W.status("pullback", m, 101)[0] == "ready"
    assert W.status("pullback", m, 103)[0] == "triggered"
    assert W.status("pullback", m, 105)[0] == "gapped"
    assert W.status("pullback", m, 97.5)[0] == "invalid"
    assert W.status("pullback", m, 94)[0] == "invalid"


def test_finished_bars_drops_today_until_close():
    idx = pd.to_datetime(["2026-12-14", "2026-12-15"])
    df = pd.DataFrame({"Close": [1.0, 2.0]}, index=idx)
    today = dt.date(2026, 12, 15)
    assert len(finished_bars({"X": df}, today, "open")["X"]) == 1
    assert len(finished_bars({"X": df}, today, "premarket")["X"]) == 1
    assert len(finished_bars({"X": df}, today, "close")["X"]) == 2


def test_history_shape():
    from scanner.run import history, HISTORY_DAYS
    idx = pd.bdate_range("2026-01-01", periods=120)
    close = pd.Series(np.linspace(50, 80, 120), index=idx)
    df = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 2e6})
    h = history(df)
    assert len(h["close"]) == len(h["dates"]) == len(h["sma20"]) == len(h["sma50"]) == HISTORY_DAYS
    assert h["close"][-1] == 80.0 and h["sma50"][0] is not None


def test_monitor_keeps_todays_dropped_setups_dropped():
    from scanner.run import monitor
    ET = ZoneInfo("America/New_York")
    now = dt.datetime(2026, 12, 17, 11, 0, tzinfo=ET)
    m = {"price": 100.0, "sma20": 99.0, "sma50": 95.0, "next_high20": 103.0}
    prev = {"trade_date": "2026-12-17", "scans": {"breakout": {"hits": [
        {"ticker": "AAA", "metrics": m, "status": "invalid", "status_note": "Fell below 50-day MA $95.00"},
        {"ticker": "BBB", "metrics": m, "status": "ready", "status_note": ""}]}}}

    class P:
        def live_prices(self, syms):
            return {s: (101.0 if s == "AAA" else 94.0, "11:00") for s in syms}

    res = monitor(P(), prev, now)
    hits = {h["ticker"]: h for h in res["scans"]["breakout"]["hits"]}
    assert hits["AAA"]["status"] == "invalid"            # price came back, but it stays dropped today
    assert hits["BBB"]["status"] == "invalid" and hits["BBB"]["dropped_at"]
    prev["trade_date"] = "2026-12-16"                     # a new day re-checks everything
    assert {h["ticker"]: h["status"] for h in monitor(P(), prev, now)["scans"]["breakout"]["hits"]}["AAA"] == "ready"


def test_quotes_refresh_only_in_market_hours():
    from scanner.run import market_open
    ET = ZoneInfo("America/New_York")
    assert not market_open(dt.datetime(2026, 12, 18, 8, 26, tzinfo=ET))
    assert market_open(dt.datetime(2026, 12, 18, 10, 0, tzinfo=ET))
    assert not market_open(dt.datetime(2026, 12, 19, 10, 0, tzinfo=ET))      # Saturday


def test_calendar_holidays_and_early_close():
    import datetime as dt
    from zoneinfo import ZoneInfo
    from scanner import calendar as K
    et = ZoneInfo("America/New_York")
    at = lambda s: dt.datetime.fromisoformat(s).replace(tzinfo=et)
    assert not K.market_open(at("2026-12-25T11:00")) and K.market_open(at("2026-12-28T11:00"))
    assert K.market_open(at("2026-12-24T12:30")) and not K.market_open(at("2026-12-24T13:30"))
    assert not K.market_open(at("2026-12-28T09:30")) and not K.market_open(at("2026-12-26T11:00"))
    assert K.next_trading_day(dt.date(2026, 12, 24)) == dt.date(2026, 12, 28)
    from scanner.watch import resolve_mode
    assert resolve_mode(at("2026-12-25T10:00")) is None
