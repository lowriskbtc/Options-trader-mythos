"""Overall stock market mood, from the same Yahoo data the scanner pulls, plus the VIX.

The mood score runs from -100 to +100 and averages four parts, each from -1 to +1:
  breadth    scanned stocks up in the last finished session minus those down
  trend      share of scanned stocks above their 50-day MA
  indexes    SPY and QQQ against their 20- and 50-day MAs (at the current price when there is one)
  vix        the VIX level (13 or lower is calm, 28 or higher is fearful) and whether it sits under its 20-day MA
Full scans work out all four. Price checks between them refresh the indexes and the VIX at current prices
and keep breadth and trend from the last full scan.
It describes the market. It is logged with every setup and paper trade so its value can be tested; it is not a trade filter.
"""
import math

INDEXES = (("SPY", "S&P 500"), ("QQQ", "Nasdaq 100"))
VIX = "^VIX"
HISTORY_POINTS = 200        # about 5 market days of 15-minute runs
LABELS = [(35, "Risk-on"), (10, "Leaning bullish"), (-10, "Mixed"), (-35, "Leaning bearish")]


def label(score):
    for floor, name in LABELS:
        if score >= floor:
            return name
    return "Risk-off"


def _clamp(v):
    return max(-1.0, min(1.0, v))


def _num(v):
    try:
        v = float(v)
        return None if math.isnan(v) or math.isinf(v) else v
    except (TypeError, ValueError):
        return None


def _index(df, live=None):
    """Price, change on the day and where it sits against its 20- and 50-day MAs."""
    if df is None or len(df) < 51:
        return None
    close = df["Close"]
    last, prior = _num(close.iloc[-1]), _num(close.iloc[-2])
    s20, s50 = _num(close.iloc[-20:].mean()), _num(close.iloc[-50:].mean())
    px, base = (live, last) if live else (last, prior)       # with a current price, "today" runs from the last close
    if not (px and base and s20 and s50):
        return None
    return {"price": round(px, 2), "change_pct": round((px / base - 1) * 100, 3), "ref_close": round(base, 4),
            "sma20": round(s20, 4), "sma50": round(s50, 4), "above_sma20": px >= s20, "above_sma50": px >= s50, "live": bool(live)}


def _vix(df, live=None):
    if df is None or len(df) < 20:
        return None
    close = df["Close"]
    last, s20 = _num(close.iloc[-1]), _num(close.iloc[-20:].mean())
    v = live or last
    if not (v and s20):
        return None
    return {"value": round(v, 2), "sma20": round(s20, 4), "ref_close": round(last, 4), "live": bool(live)}


def _breadth(bars):
    up = down = n = above = trend_n = 0
    for df in bars.values():
        c = df["Close"]
        if len(c) >= 2:
            a, b = _num(c.iloc[-1]), _num(c.iloc[-2])
            if a and b:
                n += 1
                up += a > b
                down += a < b
        if len(c) >= 50:
            last, s50 = _num(c.iloc[-1]), _num(c.iloc[-50:].mean())
            if last and s50:
                trend_n += 1
                above += last >= s50
    return {"stocks": n, "up": up, "down": down, "above_sma50": above, "trend_stocks": trend_n}


def _score(b, idx, vix):
    parts = {}
    if b["stocks"]:
        parts["breadth"] = (b["up"] - b["down"]) / b["stocks"]
    if b["trend_stocks"]:
        parts["trend"] = b["above_sma50"] / b["trend_stocks"] * 2 - 1
    ix = [i for i in idx.values() if i]
    if ix:
        parts["indexes"] = sum((0.5 if i["above_sma20"] else -0.5) + (0.5 if i["above_sma50"] else -0.5) for i in ix) / len(ix)
    if vix:
        level = _clamp((20.5 - vix["value"]) / 7.5)
        slope = _clamp((vix["sma20"] - vix["value"]) / vix["sma20"] * 4)
        parts["vix"] = 0.7 * level + 0.3 * slope
    return parts


def _where(i):
    return ("above" if i["above_sma20"] and i["above_sma50"] else "below" if not i["above_sma20"] and not i["above_sma50"]
            else "between")


def _build(b, idx, vix, now, prev_history):
    parts = _score(b, idx, vix)
    if not parts:
        return None
    score = round(sum(parts.values()) / len(parts) * 100)
    name = label(score)
    bits = []
    if b["stocks"]:
        bits.append(f"{b['up']} of {b['stocks']} scanned stocks rose in the last session")
    if b["trend_stocks"]:
        bits.append(f"{round(b['above_sma50'] / b['trend_stocks'] * 100)}% are above their 50-day average")
    spy = idx.get("SPY")
    if spy:
        bits.append(f"the S&P 500 (SPY) is {spy['change_pct']:+.1f}% {'today' if spy['live'] else 'on the day'} and {_where(spy)} its 20- and 50-day averages")
    if vix:
        bits.append(f"the VIX is {vix['value']:.1f}, {'below' if vix['value'] < vix['sma20'] else 'above'} its 20-day average")
    summary = f"{name}: " + (", ".join(bits[:-1]) + ", and " + bits[-1] if len(bits) > 1 else bits[0] if bits else "") + "."
    t = int(now.timestamp() * 1000)
    hist = [p for p in (prev_history or []) if isinstance(p, dict) and p.get("t", 0) < t]
    hist = (hist + [{"t": t, "score": score}])[-HISTORY_POINTS:]
    return {"score": score, "label": name, "summary": summary, "parts": {k: round(v, 2) for k, v in parts.items()},
            **b, "indexes": {k: v for k, v in idx.items() if v}, "names": dict(INDEXES), "vix": vix,
            "history": hist, "breadth_at": None}


def full(provider, bars, now, live=None, prev=None, closed=False):
    """Full scan: bars are the finished daily candles of the whole universe. live: {sym: (price, time)} for SPY, QQQ, ^VIX.
    closed: after the close, when today's candle counts as finished."""
    live = live or {}
    extra = provider.bars([VIX] + [s for s, _ in INDEXES if s not in bars])
    if not closed:
        extra = {s: df[df.index.date < now.date()] for s, df in extra.items()}
    lv = lambda s: _num((live.get(s) or (None,))[0])
    idx = {s: _index(bars.get(s) if s in bars else extra.get(s), lv(s)) for s, _ in INDEXES}
    vix = _vix(extra.get(VIX), lv(VIX))
    stocks = {s: df for s, df in bars.items() if s != VIX}
    out = _build(_breadth(stocks), idx, vix, now, (prev or {}).get("history"))
    if out:
        out["breadth_at"] = max((df.index[-1].date() for df in stocks.values() if len(df)), default=None)
    return out


def refresh(prev, live, now):
    """Price check: the same breadth and trend, the indexes and the VIX at current prices."""
    if not prev or not prev.get("parts"):
        return prev
    b = {k: prev.get(k) or 0 for k in ("stocks", "up", "down", "above_sma50", "trend_stocks")}
    idx = {}
    for s, _ in INDEXES:
        i, px = (prev.get("indexes") or {}).get(s), _num((live.get(s) or (None,))[0])
        if i and px:
            i = {**i, "price": round(px, 2), "change_pct": round((px / i["ref_close"] - 1) * 100, 3),
                 "above_sma20": px >= i["sma20"], "above_sma50": px >= i["sma50"], "live": True}
        idx[s] = i
    vix, px = prev.get("vix"), _num((live.get(VIX) or (None,))[0])
    if vix and px:
        vix = {**vix, "value": round(px, 2), "live": True}
    out = _build(b, idx, vix, now, prev.get("history"))
    if out:
        out["breadth_at"] = prev.get("breadth_at")
    return out


def brief(mood):
    """What goes into each log row."""
    m = mood or {}
    spy, vix = (m.get("indexes") or {}).get("SPY") or {}, m.get("vix") or {}
    return {"mood": m.get("score"), "mood_label": m.get("label"), "mood_parts": m.get("parts"),
            "spy_change_pct": spy.get("change_pct"), "vix": vix.get("value")}
