"""Watchlist status once price moves away from the setup's close."""
import datetime as dt

from . import config as C

ORDER = {"ready": 0, "triggered": 1, "gapped": 2, "invalid": 3}


def _hhmm(s):
    h, m = s.split(":")
    return dt.time(int(h), int(m))


def resolve_mode(now: dt.datetime) -> str | None:
    """Pick close / premarket / open from Eastern time. None = outside every window."""
    from .calendar import trading_day
    if not trading_day(now.date()):
        return None             # weekends and NYSE holidays
    t = now.time()
    for mode, (a, b) in C.MODE_WINDOWS.items():
        if _hhmm(a) <= t < _hhmm(b) or (b == "23:59" and t >= _hhmm(a)):
            return mode
    return None


def next_weekday(d: dt.date) -> dt.date:
    """The next trading day (weekends and NYSE holidays skipped)."""
    from .calendar import next_trading_day
    return next_trading_day(d)


def status(scan: str, m: dict, price: float) -> tuple[str, str]:
    """(status, note) for a hit at `price`, using levels from its setup close."""
    chase = C.WATCH["max_chase_pct"]

    if scan == "breakout":
        lvl = m["next_high20"]
        if price < m["sma50"]:
            return "invalid", f"Fell below 50-day MA ${m['sma50']:.2f}"
        if price > lvl:
            past = (price / lvl - 1) * 100
            if past > chase:
                return "gapped", f"{past:.1f}% above 20-day high ${lvl:.2f} — chasing"
            return "triggered", f"Breaking out over 20-day high ${lvl:.2f}"
        return "ready", f"{(lvl - price) / lvl * 100:.1f}% below 20-day high ${lvl:.2f}"

    if scan == "breakdown":
        lvl = m["next_low20"]
        if price > m["sma50"]:
            return "invalid", f"Reclaimed 50-day MA ${m['sma50']:.2f}"
        if price < lvl:
            past = (1 - price / lvl) * 100
            if past > chase:
                return "gapped", f"{past:.1f}% below 20-day low ${lvl:.2f} — chasing"
            return "triggered", f"Breaking down under 20-day low ${lvl:.2f}"
        return "ready", f"{(price - lvl) / lvl * 100:.1f}% above 20-day low ${lvl:.2f}"

    # pullback
    band = C.PULLBACK["sma20_band_pct"]
    if price < m["sma50"]:
        return "invalid", f"Broke below 50-day MA ${m['sma50']:.2f}"
    d = (price / m["sma20"] - 1) * 100
    if d < -band:
        return "invalid", f"Lost the 20-day MA by {-d:.1f}%"
    if d > band + chase:
        return "gapped", f"Bounced {d:.1f}% above 20-day MA — chasing"
    if d > band:
        return "triggered", f"Bouncing off 20-day MA ${m['sma20']:.2f}"
    return "ready", f"At 20-day MA ${m['sma20']:.2f} ({d:+.1f}%)"
