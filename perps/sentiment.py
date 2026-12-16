"""Overall crypto market mood, from the same Hyperliquid data the scanner pulls, plus the
daily Crypto Fear & Greed Index (alternative.me, free, no key).

The mood score runs from -100 to +100 and averages four parts, each from -1 to +1:
  breadth    markets up today minus markets down, over every perp with real volume
  trend      share of scanned markets above their 50-hour MA
  bitcoin    BTC against its 20- and 50-hour MAs
  funding    open-interest-weighted funding (positive: longs pay to stay long)
It describes the market. It is not a signal to trade.
"""
import json
import urllib.request

MIN_VOLUME_USD = 1_000_000
HISTORY_POINTS = 96          # 24 hours of 15-minute runs
FNG_URL = "https://api.alternative.me/fng/?limit=1"
LABELS = [(35, "Risk-on"), (10, "Leaning bullish"), (-10, "Mixed"), (-35, "Leaning bearish")]


def label(score):
    for floor, name in LABELS:
        if score >= floor:
            return name
    return "Risk-off"


def fear_greed(timeout=8):
    """{"value": 0-100, "label": "Fear", "updated": unix seconds} or None."""
    try:
        req = urllib.request.Request(FNG_URL, headers={"User-Agent": "setup-scanner/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.load(r)["data"][0]
        return {"value": int(d["value"]), "label": d["value_classification"], "updated": int(d["timestamp"])}
    except Exception as e:
        print(f"Fear & Greed unavailable ({type(e).__name__})")
        return None


def _clamp(v):
    return max(-1.0, min(1.0, v))


def _chg(m):
    px = m.get("mid") or m.get("mark")
    return (px / m["prev_day"] - 1) * 100 if px and m.get("prev_day") else None


def _coin(m, snap):
    if not m:
        return None
    s = snap or {}
    px = m.get("mid") or m.get("mark")
    return {"price": px, "change_24h_pct": _chg(m),
            "above_sma20": bool(s) and px >= s["sma20"], "above_sma50": bool(s) and px >= s["sma50"],
            "rsi": s.get("rsi"), "funding_apr_pct": (m.get("funding_hr") or 0) * 24 * 365 * 100}


def compute(markets, snaps, now, prev_history=None, fng=None):
    act = [m for m in markets if not m["delisted"] and (m["vol24_usd"] or 0) >= MIN_VOLUME_USD and _chg(m) is not None]
    by = {m["coin"]: m for m in markets}
    if not act:
        return None
    chg = sorted(_chg(m) for m in act)
    up = sum(c > 0 for c in chg)
    down = sum(c < 0 for c in chg)
    vol = sum(m["vol24_usd"] for m in act)
    vw = sum(_chg(m) * m["vol24_usd"] for m in act) / vol if vol else 0
    oi = sum(m["oi_usd"] or 0 for m in act)
    f_apr = sum((m["funding_hr"] or 0) * (m["oi_usd"] or 0) for m in act) / oi * 24 * 365 * 100 if oi else 0
    f_pos = sum((m["funding_hr"] or 0) > 0 for m in act)
    trend = [s for s in snaps.values() if s.get("sma50")]
    above50 = sum(s["price"] >= s["sma50"] for s in trend)
    btc = _coin(by.get("BTC"), snaps.get("BTC"))
    eth = _coin(by.get("ETH"), snaps.get("ETH"))

    parts = {"breadth": (up - down) / len(act),
             "trend": (above50 / len(trend)) * 2 - 1 if trend else 0.0,
             "bitcoin": ((0.5 if btc["above_sma20"] else -0.5) + (0.5 if btc["above_sma50"] else -0.5)) if btc and snaps.get("BTC") else 0.0,
             "funding": _clamp(f_apr / 30)}
    score = round(sum(parts.values()) / len(parts) * 100)
    name = label(score)

    bits = [f"{up} of {len(act)} markets are up in the last 24 hours"]
    if btc and btc["change_24h_pct"] is not None:
        where = ("above" if btc["above_sma20"] and btc["above_sma50"] else "below" if not btc["above_sma20"] and not btc["above_sma50"]
                 else "between")
        bits.append(f"BTC is {btc['change_24h_pct']:+.1f}% and {where} its 20- and 50-hour averages")
    crowd = "longs paying shorts" if f_apr > 1 else "shorts paying longs" if f_apr < -1 else "close to flat"
    bits.append(f"funding is {f_apr:+.0f}% a year, {crowd}")
    summary = f"{name}: " + ", ".join(bits[:-1]) + ", and " + bits[-1] + "."
    if fng:
        summary += f" The daily Fear & Greed Index reads {fng['value']} ({fng['label']})."

    hist = [p for p in (prev_history or []) if isinstance(p, dict) and p.get("t", 0) < int(now.timestamp() * 1000)]
    hist = (hist + [{"t": int(now.timestamp() * 1000), "score": score, "up_pct": round(up / len(act) * 100)}])[-HISTORY_POINTS:]
    return {"score": score, "label": name, "summary": summary, "parts": {k: round(v, 2) for k, v in parts.items()},
            "markets": len(act), "up": up, "down": down, "median_change_pct": chg[len(chg) // 2],
            "volume_weighted_change_pct": vw, "above_sma50": above50, "trend_markets": len(trend),
            "funding_apr_pct": f_apr, "funding_positive": f_pos, "open_interest_usd": oi, "volume_24h_usd": vol,
            "btc": btc, "eth": eth, "fear_greed": fng, "history": hist,
            "min_volume_usd": MIN_VOLUME_USD}
