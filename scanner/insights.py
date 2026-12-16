"""A short plain-English read for each setup: what it needs to trigger, how far away that is,
and whether its options can be traded.

Written from the numbers on every run. If an ANTHROPIC_API_KEY is set (a GitHub secret),
Claude writes the reads instead, from the same numbers; any failure falls back to the
built-in version. Reads describe the setup. They never tell anyone to buy or sell.
"""
import json
import os
import urllib.request

MODEL = os.environ.get("INSIGHT_MODEL", "claude-haiku-5-5")
API_URL = "https://api.anthropic.com/v1/messages"


def _m(v, d=2):
    return f"${v:,.{d}f}"


def _level(key, m, band):
    if key == "breakout":
        return m.get("next_high20") or m.get("high20"), "20-day high"
    if key == "breakdown":
        return m.get("next_low20") or m.get("low20"), "20-day low"
    return m["sma20"] * (1 + band / 100), f"bounce level ({band:g}% over the 20-day MA)"


def _best(h):
    cs = h.get("contracts") or []
    ok = [c for c in cs if c.get("passes")]
    if ok:
        return min(ok, key=lambda c: c["spread_pct"] or 99), True
    priced = [c for c in cs if c.get("spread_pct") is not None]
    return (min(priced, key=lambda c: c["spread_pct"]) if priced else (cs[0] if cs else None)), False


def rule_read(key, side, h, results):
    """2 to 3 sentences from the data alone."""
    m, t = h["metrics"], h["ticker"]
    band = results.get("pullback_band_pct", 2)
    chase = results.get("chase_pct", 2)
    px = (h.get("live") or {}).get("price") or m["price"]
    lv, what = _level(key, m, band)
    st = h.get("status") or "ready"
    out = []

    if st == "invalid":
        if key == "breakdown":
            out.append(f"{t} climbed back above its 50-day MA ({_m(m['sma50'])}), so the put setup no longer holds. "
                       f"It would need to fall back under that line to count again.")
        elif key == "pullback" and px >= m["sma50"]:
            out.append(f"{t} slipped more than {band:g}% under its 20-day MA ({_m(m['sma20'])}), so this is no longer a clean pullback.")
        else:
            out.append(f"{t} fell below its 50-day MA ({_m(m['sma50'])}), so the call setup no longer holds. "
                       f"It would need to reclaim that line to count again.")
    elif key == "breakout":
        d = (px / lv - 1) * 100
        if st == "ready":
            out.append(f"{t} is {abs(d):.1f}% below its 20-day high of {_m(lv)}; a move above it triggers the call setup.")
        elif st == "triggered":
            out.append(f"{t} broke above its 20-day high of {_m(lv)} and is {d:.1f}% past it, still inside the {chase:g}% fresh-trigger zone.")
        else:
            out.append(f"{t} is already {d:.1f}% past its 20-day high of {_m(lv)}; buying here would be chasing the move.")
        out.append(f"RSI is {m['rsi']:.0f} and volume is running {m['vol_ratio']:.2f}× its 20-day average"
                   f"{', with the bands squeezed tight' if (m.get('bb_rank') or 100) <= 25 else ''}.")
    elif key == "breakdown":
        d = (1 - px / lv) * 100
        if st == "ready":
            out.append(f"{t} is {abs(d):.1f}% above its 20-day low of {_m(lv)}; a drop below it triggers the put setup.")
        elif st == "triggered":
            out.append(f"{t} broke under its 20-day low of {_m(lv)} and is {d:.1f}% below it, still inside the {chase:g}% fresh-trigger zone.")
        else:
            out.append(f"{t} is already {d:.1f}% under its 20-day low of {_m(lv)}; buying puts here would be chasing the move.")
        out.append(f"RSI is {m['rsi']:.0f} and volume is running {m['vol_ratio']:.2f}× its 20-day average.")
    else:  # pullback
        d = (px / m["sma20"] - 1) * 100
        if st == "ready":
            out.append(f"{t} is sitting at its 20-day MA ({_m(m['sma20'])}, {d:+.1f}%); a bounce above {_m(lv)} triggers the call setup.")
        elif st == "triggered":
            out.append(f"{t} is bouncing off its 20-day MA ({_m(m['sma20'])}) and is {d:+.1f}% above it, a fresh trigger.")
        else:
            out.append(f"{t} already bounced {d:.1f}% above its 20-day MA ({_m(m['sma20'])}); buying here would be chasing.")
        out.append(f"RSI {m['rsi']:.0f} and volume at {m['vol_ratio']:.2f}× its 20-day average fit a quiet pullback.")

    best, ok = _best(h)
    if best is None:
        out.append("No option expires 7 to 14 days out, so paper trading can't take it.")
    elif ok:
        out.append(f"Tradable: the ${best['strike']:g} {side} for {best['expiry'][5:].replace('-', '/')} has a {best['spread_pct']:.1f}% spread and {best['open_interest']:,} open interest.")
    elif st != "invalid":
        why = "; ".join(best.get("fail_reasons") or []) or "fails the liquidity filters"
        out.append(f"No contract passes the liquidity filters yet ({why}), so paper trading would skip it.")
    if h.get("earnings_before_exp") and h.get("earnings_date"):
        out.append(f"Earnings on {h['earnings_date'][5:].replace('-', '/')} land before expiry, so expect a swing in option prices.")
    return " ".join(out)


def _facts(results):
    """The numbers Claude gets, per setup."""
    rows = []
    for key, scan in results["scans"].items():
        for h in scan["hits"]:
            best, ok = _best(h)
            m = h["metrics"]
            lv, what = _level(key, m, results.get("pullback_band_pct", 2))
            rows.append({
                "ticker": h["ticker"], "setup": scan["label"], "side": scan["side"], "status": h.get("status"),
                "status_note": h.get("status_note"), "price_now": (h.get("live") or {}).get("price") or m["price"],
                "last_close": m["price"], "trigger_level": round(lv, 2), "trigger_is": what,
                "sma20": round(m["sma20"], 2), "sma50": round(m["sma50"], 2), "rsi": round(m["rsi"], 1),
                "volume_5d_vs_20d": round(m["vol_ratio"], 2), "band_width_rank_pct": m.get("bb_rank"),
                "earnings_date": h.get("earnings_date"), "earnings_before_expiry": h.get("earnings_before_exp"),
                "best_contract": best and {k: best.get(k) for k in ("strike", "expiry", "dte", "bid", "ask", "spread_pct", "open_interest", "fail_reasons")},
                "best_contract_passes_liquidity": ok,
            })
    return rows


SYSTEM = (
    "You write short reads of options setups for a personal scanner dashboard. For each setup, write 2 to 3 plain sentences: "
    "where price sits against the level that triggers it, what would trigger or invalidate it, and whether its best contract "
    "is liquid enough to trade (mention the earnings date if it falls before expiry). Use only the numbers given, with dollar "
    "signs and 2 decimals for prices. Describe; never tell the reader to buy, sell or hold, and make no predictions. "
    "Reply with only a JSON object mapping each ticker to its read."
)


def claude_reads(results, key=None, timeout=40):
    return claude_json(_facts(results), SYSTEM, key, timeout)


def claude_json(rows, system, key=None, timeout=40, by="ticker"):
    """Send rows of facts, get back {name: read}. Empty when there is no key or no rows."""
    key = key or os.environ.get("ANTHROPIC_API_KEY")
    if not key or not rows:
        return {}
    body = json.dumps({"model": MODEL, "max_tokens": 1500, "system": system,
                       "messages": [{"role": "user", "content": json.dumps(rows)}]}).encode()
    req = urllib.request.Request(API_URL, data=body, method="POST", headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
    text = text[text.find("{"): text.rfind("}") + 1]
    reads = json.loads(text)
    return {str(k): str(v).strip() for k, v in reads.items() if isinstance(v, str) and v.strip()}


def add(results):
    """Attach h['insight'] and h['insight_by'] to every hit. Never raises."""
    try:
        ai = claude_reads(results)
    except Exception as e:  # network, quota, bad JSON: keep the built-in reads
        print(f"Claude reads unavailable ({type(e).__name__}): using built-in reads")
        ai = {}
    for key, scan in results.get("scans", {}).items():
        for h in scan.get("hits", []):
            try:
                if h["ticker"] in ai:
                    h["insight"], h["insight_by"] = ai[h["ticker"]], "claude"
                else:
                    h["insight"], h["insight_by"] = rule_read(key, scan.get("side"), h, results), "rules"
            except Exception as e:
                print(f"read failed for {h.get('ticker')}: {e}")
    results["insights_by"] = "claude" if ai else "rules"
    return results
