"""Paper trading for perps: simulated positions, never an order.

Each run (every ~15 minutes):
  1. walks the candles since the last check for every open position, so a stop or target
     touched between runs is caught (stop first when one candle touched both, and a
     liquidation before either when it comes first)
  2. charges funding for the hours held (longs pay positive funding, shorts receive it)
  3. closes on the time limit or when the setup turns invalid
  4. if paper trading is on, opens positions on setups that just triggered

Fills: market entries at Hyperliquid's impact price (what a real taker order would pay),
taker fee on both sides.
"""
import datetime as dt
import json
import os

SETTINGS_PATH = "perps_settings.json"
STATE_PATH = "docs/data/perps_paper.json"

DEFAULTS = {
    "enabled": False,
    "starting_cash": 10000,
    "margin_per_trade": 500,       # dollars of margin per position
    "leverage": 3,                 # capped at each market's max
    "max_open_positions": 4,
    "enter_on": ["triggered"],
    "stop_atr": 1.5,               # stop this many 1h ATRs from entry
    "target_atr": 3.0,             # target this many ATRs from entry (2R)
    "max_hold_hours": 48,
    "taker_fee_bps": 4.5,          # Hyperliquid base taker fee
    "exit_if_invalid": True,
    "reentry_cooldown_hours": 12,
}


def load_settings(path=SETTINGS_PATH):
    s = dict(DEFAULTS)
    try:
        with open(path) as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    return s


def new_state(s):
    return {"cash": float(s["starting_cash"]), "starting_cash": float(s["starting_cash"]), "next_id": 1,
            "positions": [], "closed": [], "equity": [], "events": []}


def load_state(s, path=STATE_PATH):
    try:
        with open(path) as f:
            st = json.load(f)
        if "positions" in st and "cash" in st:
            return st
    except (OSError, ValueError):
        pass
    return new_state(s)


def _write(st, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(st, f, separators=(",", ":"))


def _event(st, now, text):
    st["events"].insert(0, {"t": now.isoformat(), "text": text})
    del st["events"][200:]


def _px(v):
    return f"${v:,.6g}" if v < 1 else f"${v:,.2f}" if v < 10_000 else f"${v:,.0f}"


def _dir(p):
    return 1 if p["side"] == "long" else -1


def upnl(p, mark):
    return (mark - p["entry"]) * p["size"] * _dir(p)


def equity(st):
    return st["cash"] + sum(p["margin"] + upnl(p, p.get("mark", p["entry"])) for p in st["positions"])


def _close(st, s, p, price, now, reason):
    fee = abs(price * p["size"]) * s["taker_fee_bps"] / 10_000
    gross = upnl(p, price)
    st["cash"] += p["margin"] + gross - fee
    pnl = gross - fee - p["entry_fee"] - p["funding_paid"]
    if reason == "liquidated":   # the margin is gone, whatever the price math says
        st["cash"] -= max(0.0, p["margin"] + gross - fee)
        pnl = -(p["margin"] + p["entry_fee"] + p["funding_paid"])
    st["positions"].remove(p)
    done = {**p, "exit": price, "exit_time": now.isoformat(), "reason": reason, "pnl": round(pnl, 2),
            "pnl_pct": round(pnl / p["margin"] * 100, 1), "exit_fee": round(fee, 4)}
    for k in ("mark", "mark_time"):
        done.pop(k, None)
    st["closed"].insert(0, done)
    _event(st, now, f"Closed {p['label']} at {_px(price)}: {reason}, "
                    f"{'+' if pnl >= 0 else '−'}${abs(pnl):,.2f} ({'+' if pnl >= 0 else '−'}{abs(done['pnl_pct']):.1f}% on margin)")


def _walk(p, bars):
    """First exit touched in the candles since the last check: (price, reason) or None."""
    d = _dir(p)
    for _, b in bars.iterrows():
        lo, hi = float(b["Low"]), float(b["High"])
        worst, best = (lo, hi) if d == 1 else (hi, lo)
        if (worst - p["liq"]) * d <= 0 and (p["liq"] - p["stop"]) * d >= 0:   # liquidation comes before the stop
            return p["liq"], "liquidated"
        if (worst - p["stop"]) * d <= 0:
            return p["stop"], f"stop {p['stop_atr']:g} ATR hit"
        if (best - p["target"]) * d >= 0:
            return p["target"], f"target {p['target_atr']:g} ATR reached"
    return None


def manage(st, s, hl, results, markets, now):
    hits = {(h["coin"], k): h for k, sc in results.get("scans", {}).items() for h in sc.get("hits", [])}
    now_ms = int(now.timestamp() * 1000)
    for p in list(st["positions"]):
        mk = markets.get(p["coin"]) or {}
        last = p.get("checked_ms", p["opened_ms"])
        bars = hl.candles(p["coin"], "15m", last, now_ms)
        if bars is not None and len(bars):
            bars = bars[bars["t"] >= last]          # only candles that opened after the last check (or the entry)
            hit = _walk(p, bars)
        else:
            hit = None
        hours = max(0.0, (now_ms - last) / 3_600_000)
        mark = mk.get("mark") or mk.get("mid") or p.get("mark", p["entry"])
        fund = mk.get("funding_hr") or 0.0
        pay = fund * hours * abs(mark * p["size"]) * _dir(p)     # >0 means this position pays
        p["funding_paid"] = round(p["funding_paid"] + pay, 6)
        st["cash"] -= pay
        p["checked_ms"] = now_ms
        p["mark"], p["mark_time"] = mark, now.isoformat()
        if hit:
            _close(st, s, p, hit[0], now, hit[1])
            continue
        held_h = (now_ms - p["opened_ms"]) / 3_600_000
        exit_px = (mk.get("impact_bid") if p["side"] == "long" else mk.get("impact_ask")) or mark
        if held_h >= s["max_hold_hours"]:
            _close(st, s, p, exit_px, now, f"held {s['max_hold_hours']:g} hours")
            continue
        h = hits.get((p["coin"], p["setup"]))
        if s["exit_if_invalid"] and h and h.get("status") == "invalid":
            _close(st, s, p, exit_px, now, "setup turned invalid")


def _entry_facts(h, mk, results):
    """The numbers behind an entry, kept with the trade so the rules can be tuned from results."""
    from . import config as C
    m, live, mood = h["metrics"], h.get("live") or {}, results.get("sentiment") or {}
    r = lambda v, n=3: None if v is None else round(float(v), n)
    return {"rules": C.RULES, "rsi": r(m.get("rsi"), 1), "atr_pct": r(m.get("atr_pct")), "bb_rank": r(m.get("bb_rank"), 1),
            "vol_ratio": r(m.get("vol_ratio")), "past_trigger_atr": r(h.get("past_trigger_atr")),
            "funding_apr_pct": r((mk.get("funding_hr") or 0) * 24 * 365 * 100, 1), "spread_bps": r(live.get("spread_bps"), 2),
            "vol24_usd": r(mk.get("vol24_usd"), 0), "mood": mood.get("score"), "mood_label": mood.get("label")}


def enter(st, s, results, markets, now):
    if not s["enabled"]:
        return
    held = {p["coin"] for p in st["positions"]}
    cool = now - dt.timedelta(hours=s["reentry_cooldown_hours"])
    held |= {c["coin"] for c in st["closed"] if dt.datetime.fromisoformat(c["exit_time"]) > cool}
    for key, scan in results.get("scans", {}).items():
        for h in scan.get("hits", []):
            if len(st["positions"]) >= s["max_open_positions"]:
                return
            coin, side = h["coin"], scan["side"]
            if coin in held or h.get("status") not in s["enter_on"]:
                continue
            mk = markets.get(coin) or {}
            fill = (mk.get("impact_ask") if side == "long" else mk.get("impact_bid")) or mk.get("mid")
            if not fill:
                continue
            lev = max(1, min(int(s["leverage"]), int(mk.get("max_leverage") or 1)))
            margin = float(s["margin_per_trade"])
            fee = margin * lev * s["taker_fee_bps"] / 10_000
            if margin + fee > st["cash"]:
                continue
            a, d = h["metrics"]["atr"], 1 if side == "long" else -1
            mm = 1 / (2 * int(mk.get("max_leverage") or lev))           # Hyperliquid maintenance margin
            p = {"id": st["next_id"], "coin": coin, "setup": key, "side": side, "lev": lev,
                 "entry": fill, "size": margin * lev / fill, "margin": margin, "entry_fee": round(fee, 4),
                 "stop": fill - d * s["stop_atr"] * a, "target": fill + d * s["target_atr"] * a,
                 "liq": fill * (1 - d * (1 / lev - mm)), "stop_atr": s["stop_atr"], "target_atr": s["target_atr"],
                 "atr": a, "opened": now.isoformat(), "opened_ms": int(now.timestamp() * 1000),
                 "funding_paid": 0.0, "mark": fill, "why": h.get("insight"),
                 "label": f"{coin} {side} {lev}x", "at_entry": _entry_facts(h, mk, results)}
            st["next_id"] += 1
            st["cash"] -= margin + fee
            st["positions"].append(p)
            held.add(coin)
            _event(st, now, f"Opened {p['label']} at {_px(fill)} with ${margin:,.0f} margin, "
                            f"stop {_px(p['stop'])}, target {_px(p['target'])} ({scan['label'].lower()} setup triggered)")


def step(hl, results, markets, now, settings=None, path=STATE_PATH):
    s = settings or load_settings()
    st = load_state(s, path)
    if st["positions"]:
        manage(st, s, hl, results, markets, now)
    enter(st, s, results, markets, now)
    eq = round(equity(st), 2)
    if s["enabled"] or st["positions"] or st["closed"]:
        if not st["equity"] or st["equity"][-1]["equity"] != eq or len(st["equity"]) % 4 == 0:
            st["equity"].append({"t": now.isoformat(), "equity": eq})
            del st["equity"][:-700]
    st["settings"], st["updated_at"] = s, now.isoformat()
    _write(st, path)
    return st


def toggle(action, settings_path=SETTINGS_PATH, state_path=STATE_PATH):
    s = load_settings(settings_path)
    if action in ("on", "off"):
        s["enabled"] = action == "on"
    with open(settings_path, "w") as f:
        json.dump(s, f, indent=2)
        f.write("\n")
    if action == "reset":
        st = new_state(s)
    else:
        st = load_state(s, state_path)
        _event(st, dt.datetime.now(dt.timezone.utc), "Perps paper trading turned " + action)
    st["settings"] = s
    _write(st, state_path)
    print(f"perps paper trading: {action} (enabled={s['enabled']})")
