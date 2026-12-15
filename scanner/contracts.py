"""Pick 7-14 DTE contracts, ATM to N strikes OTM, and apply liquidity filters."""
import datetime as dt
import math

from . import config as C


def has_weeklies(expirations: list[str], today: dt.date) -> bool:
    c = C.CONTRACTS
    soon = [e for e in expirations
            if 0 <= (dt.date.fromisoformat(e) - today).days <= c["weekly_window_days"]]
    return len(soon) >= c["weekly_min_expirations"]


def target_expirations(expirations: list[str], today: dt.date) -> list[tuple[str, int]]:
    c = C.CONTRACTS
    out = []
    for e in expirations:
        dte = (dt.date.fromisoformat(e) - today).days
        if c["dte_min"] <= dte <= c["dte_max"]:
            out.append((e, dte))
    return out


def pick_strikes(strikes: list[float], price: float, side: str) -> list[float]:
    """ATM strike (nearest to price) plus N strikes further out of the money."""
    s = sorted(set(float(x) for x in strikes))
    if not s:
        return []
    i = min(range(len(s)), key=lambda j: abs(s[j] - price))
    n = C.CONTRACTS["strikes_out"]
    if side == "call":
        return s[i:i + n + 1]
    return list(reversed(s[max(0, i - n):i + 1]))


def _num(x, default=0.0):
    try:
        x = float(x)
        return default if math.isnan(x) else x
    except (TypeError, ValueError):
        return default


def evaluate(df, strikes: list[float], side: str, expiry: str, dte: int,
             earnings, exp_date: dt.date) -> list[dict]:
    c = C.CONTRACTS
    rows = []
    if df is None or df.empty:
        return rows
    for k in strikes:
        r = df[df["strike"] == k]
        if r.empty:
            continue
        r = r.iloc[0]
        bid, ask = _num(r.get("bid")), _num(r.get("ask"))
        oi = int(_num(r.get("openInterest")))
        mid = (bid + ask) / 2 if bid > 0 and ask > 0 else 0.0
        spread_pct = (ask - bid) / mid * 100 if mid else None
        reasons = []
        if oi <= c["min_open_interest"]:
            reasons.append(f"OI {oi} ≤ {c['min_open_interest']}")
        if spread_pct is None:
            reasons.append("no live bid/ask")
        elif spread_pct >= c["max_spread_pct"]:
            reasons.append(f"spread {spread_pct:.1f}% ≥ {c['max_spread_pct']:g}%")
        rows.append({
            "symbol": str(r.get("contractSymbol", "")),
            "type": side, "expiry": expiry, "dte": dte, "strike": k,
            "bid": bid, "ask": ask, "mid": round(mid, 3),
            "spread_pct": round(spread_pct, 2) if spread_pct is not None else None,
            "open_interest": oi, "volume": int(_num(r.get("volume"))),
            "iv": round(_num(r.get("impliedVolatility")) * 100, 1),
            "earnings_before_exp": bool(earnings and earnings <= exp_date),
            "passes": not reasons, "fail_reasons": reasons,
        })
    return rows
