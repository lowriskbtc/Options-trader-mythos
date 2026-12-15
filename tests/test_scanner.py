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
                dict(dist_high_pct=-0.5), dict(bb_rank=40), dict(vol_ratio=0.9), dict(rsi=72), dict(rsi=50)]:
        assert not setups.breakout(metrics(**bad))[0], bad


def test_pullback():
    m = metrics(rsi=45, vol_ratio=0.8, dist_sma20_pct=-1.2)
    assert setups.pullback(m)[0]
    assert not setups.pullback({**m, "rsi": 55})[0]
    assert not setups.pullback({**m, "vol_ratio": 1.2})[0]
    assert not setups.pullback({**m, "dist_sma20_pct": 3.0})[0]


def test_breakdown_mirror():
    m = metrics(sma50=110, rsi=38, dist_low_pct=2.0)
    assert setups.breakdown(m)[0]
    assert not setups.breakdown({**m, "sma50": 90})[0]
    assert not setups.breakdown({**m, "rsi": 50})[0]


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
        {"contractSymbol": "C", "strike": 105, "bid": 0.30, "ask": 0.31, "openInterest": 400, "volume": 5, "impliedVolatility": .4},
        {"contractSymbol": "D", "strike": 107.5, "bid": 0, "ask": 0, "openInterest": 900, "volume": 5, "impliedVolatility": .4},
    ])
    exp = dt.date(2026, 12, 24)
    rows = K.evaluate(df, [100, 102.5, 105, 107.5], "call", "2026-12-24", 9, dt.date(2026, 12, 20), exp)
    assert [r["passes"] for r in rows] == [True, False, False, False]
    assert all(r["earnings_before_exp"] for r in rows)
    rows = K.evaluate(df, [100], "call", "2026-12-24", 9, dt.date(2027, 1, 20), exp)
    assert not rows[0]["earnings_before_exp"]
