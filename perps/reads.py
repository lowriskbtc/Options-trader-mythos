"""Plain-English read per perps setup: built in on every run; Claude's only when asked (scanner/ask.py)."""
import datetime as dt

from scanner.insights import claude_json, load_saved, saved_read
from . import config as C
from .setups import SCANS, past_trigger_atr, trigger


def _px(v):
    return f"${v:,.6g}" if v < 1 else f"${v:,.2f}" if v < 10_000 else f"${v:,.0f}"


def _apr(f_hr):
    return f_hr * 24 * 365 * 100


def rule_read(key, h):
    m, live, coin = h["metrics"], h.get("live") or {}, h["coin"]
    px = live.get("mid") or m["price"]
    lv, what = trigger(key, m)
    side = SCANS[key]["side"]
    d = past_trigger_atr(key, m, px)
    st = h.get("status") or "ready"
    out = []
    if st == "invalid":
        out.append(f"{coin} {h.get('status_note', 'broke the setup').lower()}, so this {side} setup no longer holds.")
    elif st == "ready":
        move = "a push above" if (side == "long") else "a drop below"
        out.append(f"{coin} is {-d:.1f} ATR ({_px(abs(px - lv))}) from its {what} of {_px(lv)}; {move} it triggers the {side}.")
    elif st == "triggered":
        out.append(f"{coin} went through its {what} of {_px(lv)} and is {d:.1f} ATR past it, a fresh {side} trigger.")
    else:
        out.append(f"{coin} is already {d:.1f} ATR past its {what} of {_px(lv)}; entering now would be chasing.")
    out.append(f"RSI {m['rsi']:.0f}, volume {m['vol_ratio']:.2f}× its 20-hour average, and one hour typically moves {m['atr_pct']:.2f}%.")
    f = live.get("funding_hr")
    if f is not None:
        apr = _apr(f)
        pays = "longs pay shorts" if apr > 0 else "shorts pay longs"
        crowd = " That's high, a sign the trade is crowded." if abs(apr) >= 50 else ""
        out.append(f"Funding is {apr:+.0f}% a year, so {pays}.{crowd}")
    sp = live.get("spread_bps")
    if sp is not None and sp > C.MAX_SPREAD_BPS:
        out.append(f"The spread is wide at {sp:.1f} bps, so paper trading skips it.")
    return " ".join(out)


SYSTEM = (
    "You write short reads of crypto perpetual futures setups (Hyperliquid, 1-hour candles) for a personal "
    "scanner dashboard. For each setup, write 2 to 3 plain sentences: where price sits against the level that "
    "triggers it (in ATRs and dollars), what would trigger or invalidate it, and what funding says about who is "
    "paying whom; mention the overall market mood if it works for or against the setup. Use only the numbers given. Describe; never tell the reader to buy, sell, go long or short, and "
    "make no predictions. Reply with only a JSON object mapping each coin to its read."
)


def facts(results):
    mood = results.get("sentiment") or {}
    rows = []
    for key, scan in results["scans"].items():
        for h in scan["hits"]:
            m, live = h["metrics"], h.get("live") or {}
            lv, what = trigger(key, m)
            rows.append({"coin": h["coin"], "setup": scan["label"], "side": scan["side"], "status": h.get("status"),
                         "price_now": live.get("mid"), "trigger_level": lv, "trigger_is": what,
                         "atr_1h": m["atr"], "atrs_past_trigger": round(past_trigger_atr(key, m, live.get("mid") or m["price"]), 2),
                         "sma20_1h": m["sma20"], "sma50_1h": m["sma50"], "rsi_1h": round(m["rsi"], 1),
                         "volume_5h_vs_20h": round(m["vol_ratio"], 2), "funding_apr_pct": round(_apr(live.get("funding_hr") or 0), 1),
                         "open_interest_usd": live.get("oi_usd"), "spread_bps": live.get("spread_bps"),
                         "market_mood": mood.get("summary")})
    return rows


def claude_reads(results, key=None, timeout=40):
    return claude_json(facts(results), SYSTEM, key, timeout)


def add(results, saved=None, now=None):
    """Saved Claude read when it still applies, else the built-in read. Calls no API."""
    saved = load_saved("perps") if saved is None else saved
    now = now or dt.datetime.now(dt.timezone.utc)
    used = 0
    for key, scan in results["scans"].items():
        for h in scan["hits"]:
            s = saved_read(saved, "perps", key, h["coin"], h.get("status") or "ready", now)
            if s:
                h["insight"], h["insight_by"], h["insight_at"] = s["read"], "claude", s["at"]
                used += 1
            else:
                h["insight"], h["insight_by"] = rule_read(key, h), "rules"
    results["insights_by"] = "claude" if used else "rules"
    return results
