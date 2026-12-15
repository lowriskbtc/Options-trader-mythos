"""Indicator math and a single snapshot of the latest bar."""
import numpy as np
import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI."""
    d = close.diff()
    up = d.clip(lower=0)
    dn = -d.clip(upper=0)
    au = up.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    ad = dn.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = au / ad.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(ad != 0, 100.0)


def bb_width(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.Series:
    mid = close.rolling(n, min_periods=n).mean()
    sd = close.rolling(n, min_periods=n).std(ddof=0)
    return (2 * k * sd) / mid


def snapshot(df: pd.DataFrame, cfg: dict) -> dict | None:
    """Metrics for the most recent bar. df needs Open/High/Low/Close/Volume."""
    need = max(cfg["sma_slow"], cfg["bb_len"] + 20, cfg["level_lookback"] + 1) + 1
    if df is None or len(df) < need:
        return None

    close, high, low, vol = df["Close"], df["High"], df["Low"], df["Volume"]
    s20 = sma(close, cfg["sma_fast"])
    s50 = sma(close, cfg["sma_slow"])
    r = rsi(close, cfg["rsi_len"])
    w = bb_width(close, cfg["bb_len"], cfg["bb_std"])

    lb = cfg["level_lookback"]
    # Prior 20 sessions, excluding today, so "pre-breakout" means price has
    # not yet closed through the level.
    prior_high = high.iloc[-(lb + 1):-1].max()
    prior_low = low.iloc[-(lb + 1):-1].min()

    wv = w.dropna().tail(cfg["bb_rank_lookback"])
    bb_rank = float((wv <= wv.iloc[-1]).mean() * 100) if len(wv) >= 20 else np.nan

    v_short = vol.tail(cfg["vol_short"]).mean()
    v_long = vol.tail(cfg["vol_long"]).mean()

    c = float(close.iloc[-1])
    return {
        "date": str(pd.Timestamp(df.index[-1]).date()),
        "price": c,
        "change_pct": float((c / close.iloc[-2] - 1) * 100),
        "sma20": float(s20.iloc[-1]),
        "sma50": float(s50.iloc[-1]),
        "rsi": float(r.iloc[-1]),
        "bb_width": float(w.iloc[-1]),
        "bb_rank": bb_rank,
        "high20": float(prior_high),
        "low20": float(prior_low),
        # Levels for the NEXT session (include the latest bar)
        "next_high20": float(high.iloc[-lb:].max()),
        "next_low20": float(low.iloc[-lb:].min()),
        "dist_high_pct": float((prior_high - c) / prior_high * 100),
        "dist_low_pct": float((c - prior_low) / prior_low * 100),
        "dist_sma20_pct": float((c - s20.iloc[-1]) / s20.iloc[-1] * 100),
        "avg_volume": float(v_long),
        "vol_ratio": float(v_short / v_long) if v_long else np.nan,
    }
