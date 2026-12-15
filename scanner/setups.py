"""The three setups. Each returns (passed, checks) so the UI can show why."""
from . import config as C


def _between(x, lo, hi):
    return x is not None and lo <= x <= hi


def base(m: dict) -> list[tuple[str, bool]]:
    b = C.BASE
    return [
        (f"Price > ${b['min_price']:.0f}", m["price"] > b["min_price"]),
        (f"Avg volume > {b['min_avg_volume']/1e6:.0f}M", m["avg_volume"] > b["min_avg_volume"]),
    ]


def breakout(m: dict):
    p = C.BREAKOUT
    checks = base(m) + [
        ("Above 50-day MA", m["price"] > m["sma50"]),
        (f"0–{p['max_dist_pct']:g}% below 20-day high", _between(m["dist_high_pct"], 0, p["max_dist_pct"])),
        (f"Tight bands (width rank ≤ {p['bb_rank_max']})", m["bb_rank"] <= p["bb_rank_max"]),
        ("Rising volume (5d > 20d avg)", m["vol_ratio"] > p["vol_ratio_min"]),
        (f"RSI {p['rsi_min']}–{p['rsi_max']}", _between(m["rsi"], p["rsi_min"], p["rsi_max"])),
    ]
    return all(ok for _, ok in checks), checks


def pullback(m: dict):
    p = C.PULLBACK
    checks = base(m) + [
        ("Above 50-day MA", m["price"] > m["sma50"]),
        (f"Within ±{p['sma20_band_pct']:g}% of 20-day MA", abs(m["dist_sma20_pct"]) <= p["sma20_band_pct"]),
        (f"RSI {p['rsi_min']}–{p['rsi_max']}", _between(m["rsi"], p["rsi_min"], p["rsi_max"])),
        ("Lighter volume (5d < 20d avg)", m["vol_ratio"] < p["vol_ratio_max"]),
    ]
    return all(ok for _, ok in checks), checks


def breakdown(m: dict):
    p = C.BREAKDOWN
    checks = base(m) + [
        ("Below 50-day MA", m["price"] < m["sma50"]),
        (f"0–{p['max_dist_pct']:g}% above 20-day low", _between(m["dist_low_pct"], 0, p["max_dist_pct"])),
        (f"Tight bands (width rank ≤ {p['bb_rank_max']})", m["bb_rank"] <= p["bb_rank_max"]),
        ("Rising volume (5d > 20d avg)", m["vol_ratio"] > p["vol_ratio_min"]),
        (f"RSI {p['rsi_min']}–{p['rsi_max']}", _between(m["rsi"], p["rsi_min"], p["rsi_max"])),
    ]
    return all(ok for _, ok in checks), checks


SCANS = {
    "breakout": {"label": "Pre-breakout", "side": "call", "fn": breakout},
    "pullback": {"label": "Pullback", "side": "call", "fn": pullback},
    "breakdown": {"label": "Pre-breakdown", "side": "put", "fn": breakdown},
}
