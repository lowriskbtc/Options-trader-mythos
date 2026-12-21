import datetime as dt
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from scanner import sentiment as S

ET = ZoneInfo("America/New_York")
NOW = dt.datetime(2026, 12, 21, 11, 0, tzinfo=ET)


def frame(start, step, days=80, end="2026-12-18"):
    idx = pd.bdate_range(end=end, periods=days)
    close = start + step * np.arange(days)
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close.astype(float), "Volume": 1e6}, index=idx)


class Provider:
    def __init__(self, vix):
        self.vix = vix

    def bars(self, symbols, **_):
        today = frame(self.vix, 0, end="2026-12-21")       # holds today's forming candle, which full() drops
        today.iloc[-1, today.columns.get_loc("Close")] = 99.0
        return {"^VIX": today} if "^VIX" in symbols else {}


def test_rising_market_with_low_vix_is_risk_on():
    bars = {f"S{i}": frame(50, 0.5) for i in range(9)} | {"SPY": frame(500, 1), "QQQ": frame(400, 1)}
    m = S.full(Provider(12), bars, NOW)
    assert m["label"] == "Risk-on" and m["score"] >= 90
    assert m["up"] == 11 and m["above_sma50"] == 11
    assert m["vix"]["value"] == 12          # today's partial candle (99) was dropped
    assert m["indexes"]["SPY"]["above_sma50"] and not m["indexes"]["SPY"]["live"]
    assert len(m["history"]) == 1 and m["summary"].startswith("Risk-on: 11 of 11")


def test_falling_market_with_high_vix_is_risk_off_and_live_prices_count():
    bars = {f"S{i}": frame(200, -0.5) for i in range(9)} | {"SPY": frame(600, -1), "QQQ": frame(500, -1)}
    m = S.full(Provider(32), bars, NOW, live={"SPY": (530.0, "t"), "^VIX": (34.0, "t")})
    assert m["label"] == "Risk-off" and m["score"] <= -90
    spy = m["indexes"]["SPY"]
    assert spy["live"] and spy["price"] == 530 and round(spy["change_pct"], 2) == round((530 / spy["ref_close"] - 1) * 100, 2)
    assert m["vix"]["value"] == 34


def test_refresh_moves_indexes_and_vix_but_keeps_breadth():
    bars = {f"S{i}": frame(200, -0.5) for i in range(9)} | {"SPY": frame(600, -1), "QQQ": frame(500, -1)}
    m = S.full(Provider(30), bars, NOW)
    spy = m["indexes"]["SPY"]
    r = S.refresh(m, {"SPY": (spy["sma50"] * 1.05, "t"), "QQQ": (m["indexes"]["QQQ"]["sma50"] * 1.05, "t"), "^VIX": (12.0, "t")},
                  NOW + dt.timedelta(minutes=15))
    assert r["up"] == m["up"] and r["parts"]["breadth"] == m["parts"]["breadth"]
    assert r["parts"]["indexes"] == 1 and r["parts"]["vix"] > 0 and r["score"] > m["score"]
    assert len(r["history"]) == 2


def test_brief_and_missing_data():
    assert S.brief(None)["mood"] is None
    assert S.full(Provider(20), {}, NOW) is None or S.full(Provider(20), {}, NOW)["parts"].keys() == {"vix"}
    assert S.refresh(None, {}, NOW) is None
    assert [S.label(v) for v in (50, 20, 0, -20, -50)] == ["Risk-on", "Leaning bullish", "Mixed", "Leaning bearish", "Risk-off"]
