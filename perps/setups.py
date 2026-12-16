"""The four perps setups on finished 1h candles, and where price sits against each trigger.

Distances are measured in ATRs so one rule fits BTC and a $0.40 coin alike.
"""
import pandas as pd

from scanner.indicators import snapshot as base_snapshot
from . import config as C

ORDER = {"ready": 0, "triggered": 1, "gapped": 2, "invalid": 3}


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder ATR (HLPRO2 used a simple 14-bar mean of true range; Wilder's matches TradingView)."""
    h, l, c = df["High"], df["Low"], df["Close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def snapshot(df: pd.DataFrame) -> dict | None:
    m = base_snapshot(df, C.INDICATORS)
    if not m:
        return None
    a = float(atr(df, C.INDICATORS["atr_len"]).iloc[-1])
    if not a or a != a:
        return None
    m["atr"] = a
    m["atr_pct"] = a / m["price"] * 100
    return m


def _between(x, lo, hi):
    return x is not None and lo <= x <= hi


def _base(m, mk):
    return [(f"24h volume over ${C.MIN_VOLUME_USD / 1e6:.0f}M", (mk.get("vol24_usd") or 0) >= C.MIN_VOLUME_USD)]


def breakout_long(m, mk):
    p = C.BREAKOUT
    d = (m["high20"] - m["price"]) / m["atr"]
    checks = _base(m, mk) + [
        ("Above the 50-hour MA", m["price"] > m["sma50"]),
        (f"Within {p['max_dist_atr']:g} ATR under the 20-hour high", _between(d, 0, p["max_dist_atr"])),
        (f"Bands squeezed (width rank ≤ {p['bb_rank_max']})", m["bb_rank"] <= p["bb_rank_max"]),
        ("Volume rising (5 vs 20 hours)", m["vol_ratio"] > p["vol_ratio_min"]),
        (f"RSI {p['rsi_min']}–{p['rsi_max']}", _between(m["rsi"], p["rsi_min"], p["rsi_max"])),
    ]
    return all(ok for _, ok in checks), checks


def breakdown_short(m, mk):
    p = C.BREAKDOWN
    d = (m["price"] - m["low20"]) / m["atr"]
    checks = _base(m, mk) + [
        ("Below the 50-hour MA", m["price"] < m["sma50"]),
        (f"Within {p['max_dist_atr']:g} ATR over the 20-hour low", _between(d, 0, p["max_dist_atr"])),
        (f"Bands squeezed (width rank ≤ {p['bb_rank_max']})", m["bb_rank"] <= p["bb_rank_max"]),
        ("Volume rising (5 vs 20 hours)", m["vol_ratio"] > p["vol_ratio_min"]),
        (f"RSI {p['rsi_min']}–{p['rsi_max']}", _between(m["rsi"], p["rsi_min"], p["rsi_max"])),
    ]
    return all(ok for _, ok in checks), checks


def pullback_long(m, mk):
    p = C.PULLBACK
    d = abs(m["price"] - m["sma20"]) / m["atr"]
    checks = _base(m, mk) + [
        ("Uptrend: price and 20-hour MA above the 50-hour MA", m["price"] > m["sma50"] and m["sma20"] > m["sma50"]),
        (f"Within {p['band_atr']:g} ATR of the 20-hour MA", d <= p["band_atr"]),
        (f"RSI {p['rsi_min']}–{p['rsi_max']}", _between(m["rsi"], p["rsi_min"], p["rsi_max"])),
        ("Lighter volume (5 vs 20 hours)", m["vol_ratio"] < p["vol_ratio_max"]),
    ]
    return all(ok for _, ok in checks), checks


def rally_short(m, mk):
    p = C.RALLY
    d = abs(m["price"] - m["sma20"]) / m["atr"]
    checks = _base(m, mk) + [
        ("Downtrend: price and 20-hour MA below the 50-hour MA", m["price"] < m["sma50"] and m["sma20"] < m["sma50"]),
        (f"Within {p['band_atr']:g} ATR of the 20-hour MA", d <= p["band_atr"]),
        (f"RSI {p['rsi_min']}–{p['rsi_max']}", _between(m["rsi"], p["rsi_min"], p["rsi_max"])),
        ("Lighter volume (5 vs 20 hours)", m["vol_ratio"] < p["vol_ratio_max"]),
    ]
    return all(ok for _, ok in checks), checks


SCANS = {
    "breakout_long": {"label": "Breakout", "side": "long", "fn": breakout_long},
    "pullback_long": {"label": "Pullback", "side": "long", "fn": pullback_long},
    "breakdown_short": {"label": "Breakdown", "side": "short", "fn": breakdown_short},
    "rally_short": {"label": "Failed rally", "side": "short", "fn": rally_short},
}


def trigger(key, m):
    """(level, what it is) that fires the trade."""
    w = C.WATCH
    if key == "breakout_long":
        return m["next_high20"], "20-hour high"
    if key == "breakdown_short":
        return m["next_low20"], "20-hour low"
    if key == "pullback_long":
        return m["sma20"] + w["bounce_atr"] * m["atr"], "bounce level"
    return m["sma20"] - w["bounce_atr"] * m["atr"], "rejection level"


def past_trigger_atr(key, m, px):
    """ATRs price has gone through the trigger: below 0 still waiting."""
    lv, _ = trigger(key, m)
    sign = 1 if SCANS[key]["side"] == "long" else -1
    return sign * (px - lv) / m["atr"]


def status(key, m, px):
    w = C.WATCH
    lv, what = trigger(key, m)
    long = SCANS[key]["side"] == "long"
    if long and px < m["sma50"]:
        return "invalid", f"Fell below the 50-hour MA ${m['sma50']:,.4g}"
    if not long and px > m["sma50"]:
        return "invalid", f"Climbed above the 50-hour MA ${m['sma50']:,.4g}"
    if key == "pullback_long" and px < m["sma20"] - w["invalid_atr"] * m["atr"]:
        return "invalid", "Fell through the 20-hour MA"
    if key == "rally_short" and px > m["sma20"] + w["invalid_atr"] * m["atr"]:
        return "invalid", "Broke up through the 20-hour MA"
    d = past_trigger_atr(key, m, px)
    if d > w["chase_atr"]:
        return "gapped", f"{d:.1f} ATR past the {what} ${lv:,.4g}"
    if d >= 0:
        return "triggered", f"Through the {what} ${lv:,.4g}"
    return "ready", f"{-d:.1f} ATR from the {what} ${lv:,.4g}"
