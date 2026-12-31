"""Paper trading for perps: simulated positions, never an order.

Each run (every ~15 minutes):
  1. walks the candles since the last check for every open position, so a stop or target
     touched between runs is caught (stop first when one candle touched both, and a
     liquidation before either when it comes first)
  2. charges funding for the hours held (longs pay positive funding, shorts receive it)
  3. closes on the time limit or when the setup turns invalid
  4. if paper trading is on, opens positions on setups that just triggered
  5. shadow mood exits: when the market mood swings far against an open position, logs what closing
     right then would have made, and later the real result next to it (it never closes anything)

Fills: market entries at Hyperliquid's impact price (what a real taker order would pay), taker fee
on both sides. Stop and target exits fill at the level (or at the candle's open if it gapped through)
minus exit_slippage_bps, as a stop-market order would. Every closed trade is appended to
docs/data/logs/perps_trades.jsonl with its full detail (see scanner/tradelog.py).
"""
import datetime as dt
import json
import os

from scanner import tradelog as TL

SETTINGS_PATH = "perps_settings.json"
STATE_PATH = "docs/data/perps_paper.json"

DEFAULTS = {
    "enabled": False,
    "starting_cash": 10000,
    "margin_per_trade": 500,       # dollars of margin per position
    "leverage": 3,                 # capped at each market's max, and lowered when liquidation would come before the stop
    "liq_buffer": 1.25,            # liquidation must sit at least this many stop distances away, or the trade is skipped
    "max_open_positions": 4,
    "enter_on": ["triggered"],
    "stop_atr": 1.5,               # stop this many 1h ATRs from entry
    "target_atr": 3.0,             # target this many ATRs from entry (2R)
    "max_hold_hours": 48,
    "taker_fee_bps": 4.5,          # Hyperliquid base taker fee
    "exit_slippage_bps": 5,        # stop and target exits fill this much worse than the level
    "exit_if_invalid": True,
    "reentry_cooldown_hours": 12,
    # Claude reviews open positions and can close them early (see scanner/checkin.py)
    "claude_checkin": {"auto": True, "act": True, "min_confidence": 0.7, "every_hours": 4},
    # From 2026-12-31: no new trade when the market mood at entry is at least this far against its side
    # (a long when the mood is -10 or lower, a short when it is +10 or higher). Each skipped trade is still
    # followed on paper as a shadow, so its would-be result is recorded.
    "mood_filter": {"on": True, "min_against": 10},
    # Shadow only: log a would-be exit the first time the mood moves this many points against a position
    "mood_exit_shadow": {"swings": [20, 30, 45]},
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


LOG_DIR = TL.LOG_DIR   # set by step() next to the state file


def _iso_ms(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat() if ms else None


def trade_row(p, done, s=None):
    """One closed trade, flattened for analysis. Works for trades closed before this log existed."""
    d = _dir(p)
    entry, exitp = p["entry"], done["exit"]
    risk = abs(entry - p["stop"]) * p["size"]
    gross = upnl(p, exitp)
    fees = p["entry_fee"] + done.get("exit_fee", 0.0)
    hi, lo = p.get("hi"), p.get("lo")
    best, worst = (hi, lo) if d == 1 else (lo, hi)
    mv = lambda x: None if x is None else (x - entry) * d
    atr = p.get("atr") or None
    opened = dt.datetime.fromisoformat(p["opened"])
    closed_at = done.get("exit_bar_time") or done["exit_time"]
    hold = (dt.datetime.fromisoformat(closed_at) - opened).total_seconds() / 3600
    return {
        "market": "perps", "id": p["id"], "rules": (p.get("at_entry") or {}).get("rules"),
        "coin": p["coin"], "setup": p["setup"], "side": p["side"], "lev": p["lev"],
        "opened": p["opened"], "closed": closed_at, "logged": done["exit_time"], "hold_hours": TL.rnd(hold, 2),
        "entry": entry, "exit": exitp, "stop": p["stop"], "target": p["target"], "liq": p["liq"],
        "stop_atr": p["stop_atr"], "target_atr": p["target_atr"], "atr": atr,
        "size": p["size"], "notional": TL.rnd(entry * p["size"], 2), "margin": p["margin"],
        "entry_fee": TL.rnd(p["entry_fee"]), "exit_fee": TL.rnd(done.get("exit_fee")),
        "funding": TL.rnd(p["funding_paid"]), "costs": TL.rnd(fees + p["funding_paid"]),
        "exit_slippage_bps": done.get("exit_slippage_bps"),
        "gross_pnl": TL.rnd(gross, 2), "net_pnl": done["pnl"], "pnl_pct_margin": done["pnl_pct"],
        "risk_usd": TL.rnd(risk, 2), "r": TL.rnd(done["pnl"] / risk, 3) if risk else None,
        "move_pct": TL.rnd(mv(exitp) / entry * 100, 3),
        "mfe_pct": TL.rnd(mv(best) / entry * 100, 3) if best is not None else None,
        "mae_pct": TL.rnd(mv(worst) / entry * 100, 3) if worst is not None else None,
        "mfe_atr": TL.rnd(mv(best) / atr, 3) if best is not None and atr else None,
        "mae_atr": TL.rnd(mv(worst) / atr, 3) if worst is not None and atr else None,
        "reason": done["reason"], "exit_kind": _kind(done["reason"]), "win": done["pnl"] > 0,
        "features": p.get("at_entry") or {}, "why": p.get("why"),
        "mood_exits": p.get("mood_exits") or {},
    }


def _kind(reason):
    for k in ("target", "stop", "liquidated", "invalid", "held"):
        if k in reason:
            return {"held": "time"}.get(k, k)
    return "other"


def _close(st, s, p, price, now, reason, bar_ms=None, slip_bps=None):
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
    if bar_ms:
        done["exit_bar_time"] = _iso_ms(bar_ms)
    if slip_bps is not None:
        done["exit_slippage_bps"] = slip_bps
    for k in ("mark", "mark_time"):
        done.pop(k, None)
    st["closed"].insert(0, done)
    if p.get("shadow"):           # a position Claude closed early, still followed under the rules
        return done
    _mood_exit_result(p, done, now)
    try:
        TL.append(os.path.join(LOG_DIR, "perps_trades.jsonl"), [trade_row(p, done, s)])
    except Exception as e:
        print(f"trade log failed: {type(e).__name__}: {e}")
    _event(st, now, f"Closed {p['label']} at {_px(price)}: {reason}, "
                    f"{'+' if pnl >= 0 else '−'}${abs(pnl):,.2f} ({'+' if pnl >= 0 else '−'}{abs(done['pnl_pct']):.1f}% on margin)")
    return done


def _mood_exit_pnl(p, px, s):
    """Net P&L if the position were closed at px now: price move minus both fees and funding so far."""
    fee = abs(px * p["size"]) * s["taker_fee_bps"] / 10_000
    return round(upnl(p, px) - fee - p["entry_fee"] - p["funding_paid"], 2)


def _mood_exits(st, s, results, markets, now):
    """Shadow only. For each open position, the first time the mood has moved `swing` points against it
    since entry, record what a market exit right then would have made. Nothing is closed."""
    swings = sorted((s.get("mood_exit_shadow") or {}).get("swings") or [])
    mood = (results.get("sentiment") or {}).get("score")
    if not swings or mood is None:
        return
    for p in st["positions"]:
        m0 = (p.get("at_entry") or {}).get("mood")
        if m0 is None:
            continue
        against = (m0 - mood) * _dir(p)            # points the mood has moved against this side
        px = _exit_price(p, markets.get(p["coin"]) or {})
        if not px:
            continue
        seen = p.setdefault("mood_exits", {})
        for w in swings:
            if against >= w and str(w) not in seen:
                row = {"t": now.isoformat(), "swing": w, "mood_entry": m0, "mood_now": mood, "price": px,
                       "pnl_if_closed": _mood_exit_pnl(p, px, s)}
                seen[str(w)] = row
                try:
                    TL.append(os.path.join(LOG_DIR, "perps_mood_exits.jsonl"),
                              [{"kind": "trigger", "market": "perps", "id": p["id"], "label": p["label"], **row}])
                except Exception as e:
                    print(f"mood exit log failed: {type(e).__name__}: {e}")


def _mood_exit_result(p, done, now):
    """When a position closes, log the real result next to each mood exit it triggered.
    mood_edge > 0 means the mood exit would have made more than what actually happened."""
    rows = [{"kind": "result", "market": "perps", "t": now.isoformat(), "id": p["id"], "label": p["label"],
             "swing": int(w), "trigger_time": e["t"], "pnl_if_closed": e["pnl_if_closed"], "final_pnl": done["pnl"],
             "final_reason": done["reason"], "mood_edge": round(e["pnl_if_closed"] - done["pnl"], 2)}
            for w, e in sorted((p.get("mood_exits") or {}).items(), key=lambda x: int(x[0]))]
    if rows:
        try:
            TL.append(os.path.join(LOG_DIR, "perps_mood_exits.jsonl"), rows)
        except Exception as e:
            print(f"mood exit log failed: {type(e).__name__}: {e}")


def _exit_price(p, mk):
    """What a market exit would get now: the impact price on the closing side."""
    px = (mk.get("impact_bid") if p["side"] == "long" else mk.get("impact_ask")) or mk.get("mid") or mk.get("mark")
    return px or p.get("mark")


def _checkin_facts(st, s, results, markets, now):
    hits = {h["coin"]: (k, h) for k, sc in results.get("scans", {}).items() for h in sc.get("hits", [])}
    mood = results.get("sentiment") or {}
    out = {}
    for p in st["positions"]:
        d, mk = _dir(p), markets.get(p["coin"]) or {}
        exitp = _exit_price(p, mk)
        atr = p.get("atr") or None
        h = hits.get(p["coin"])
        m = (h[1].get("metrics") if h else None) or {}
        fee = exitp * p["size"] * s["taker_fee_bps"] / 10_000 if exitp else 0
        net_now = upnl(p, exitp) - p["entry_fee"] - fee - p["funding_paid"] if exitp else None
        risk = abs(p["entry"] - p["stop"]) * p["size"]
        in_atr = lambda v: round((v - p["entry"]) * d / atr, 2) if atr and v is not None else None
        out[str(p["id"])] = {
            "id": str(p["id"]), "position": p["label"], "setup": p["setup"], "side": p["side"],
            "entry": p["entry"], "exit_now": exitp, "net_pnl_usd_if_closed_now": round(net_now, 2) if net_now is not None else None,
            "r_if_closed_now": round(net_now / risk, 2) if net_now is not None and risk else None,
            "margin_usd": p["margin"], "move_atr_now": in_atr(exitp),
            "best_atr_so_far": in_atr(p.get("hi") if d == 1 else p.get("lo")),
            "worst_atr_so_far": in_atr(p.get("lo") if d == 1 else p.get("hi")),
            "stop": p["stop"], "target": p["target"], "stop_atr": p["stop_atr"], "target_atr": p["target_atr"],
            "hours_held": round((now - dt.datetime.fromisoformat(p["opened"])).total_seconds() / 3600, 1),
            "max_hold_hours": s["max_hold_hours"], "funding_paid_usd": round(p["funding_paid"], 3),
            "funding_apr_pct_now": round((mk.get("funding_hr") or 0) * 24 * 365 * 100, 1),
            "setup_status_now": h[1].get("status") if h else "no longer on the scan list",
            "setup_note_now": h[1].get("status_note") if h else None,
            "rsi_1h": m.get("rsi"), "volume_5h_vs_20h": m.get("vol_ratio"),
            "market_mood": mood.get("summary"), "why_opened": p.get("why"),
        }
    return out


def _run_checkin(st, s, results, markets, now, force):
    from scanner import checkin
    cs = checkin.settings_of(s)
    if not checkin.due(st, cs, now, "perps", force):
        return
    facts = _checkin_facts(st, s, results, markets, now)
    try:
        decisions = checkin.ask(list(facts.values()))
    except Exception as e:
        print(f"Claude check-in failed: {type(e).__name__}: {e}")
        return
    if not decisions:
        print("Claude check-in skipped: no ANTHROPIC_API_KEY or no answer")
        return

    def close(p, reason):
        px = _exit_price(p, markets.get(p["coin"]) or {})
        return _close(st, s, p, px, now, reason) if px else None

    rows = checkin.apply(st, decisions, facts, cs, now, "perps", close, True, LOG_DIR)
    acted = [r for r in rows if r["acted"]]
    _event(st, now, f"Claude checked {len(rows)} position{'s' if len(rows) != 1 else ''}: "
                    + (f"closed {', '.join(r['label'] for r in acted)}" if acted else "holding all"))
    print(f"Claude check-in: {len(rows)} reviewed, {len(acted)} closed")


def _manage_shadows(st, s, hl, results, markets, now):
    if not st.get("shadows"):
        return
    from scanner import checkin
    tmp = {"positions": st["shadows"], "closed": [], "cash": 0.0, "events": []}
    manage(tmp, s, hl, results, markets, now)
    for done in tmp["closed"]:
        checkin.shadow_done(done, "perps", now, LOG_DIR)
    st["shadows"] = tmp["positions"]


def _manage_mood_skips(st, s, hl, results, markets, now):
    """Follow trades the mood filter skipped, under the same rules, and record how each would have ended."""
    if not st.get("mood_skips"):
        return
    tmp = {"positions": st["mood_skips"], "closed": [], "cash": 0.0, "events": []}
    manage(tmp, s, hl, results, markets, now)
    rows = []
    for done in tmp["closed"]:
        keep = {k: done.get(k) for k in ("id", "coin", "side", "setup", "lev", "entry", "exit", "opened", "exit_time",
                                         "reason", "pnl", "pnl_pct", "mood_at_entry", "label")}
        st.setdefault("mood_skips_closed", []).insert(0, keep)
        rows.append({"kind": "skipped_trade", "market": "perps", "t": now.isoformat(), **keep})
    st["mood_skips_closed"] = st.get("mood_skips_closed", [])[:400]
    st["mood_skips"] = tmp["positions"]
    if rows:
        try:
            TL.append(os.path.join(LOG_DIR, "perps_mood_skips.jsonl"), rows)
        except Exception as e:
            print(f"mood skip log failed: {type(e).__name__}: {e}")


def _track(p, hi, lo):
    """Highest and lowest price seen while the position was open (for best/worst move)."""
    p["hi"] = max(p.get("hi", p["entry"]), hi)
    p["lo"] = min(p.get("lo", p["entry"]), lo)


def _walk(p, bars, slip_bps=0.0):
    """First exit touched in the candles since the last check: (price, reason, bar ms) or None.
    Stops fill at the level, or at the open if the candle opened past it, then slippage on top."""
    d = _dir(p)
    slip = slip_bps / 10_000
    for _, b in bars.iterrows():
        lo, hi = float(b["Low"]), float(b["High"])
        op = float(b["Open"]) if "Open" in b and b["Open"] == b["Open"] else None
        worst, best = (lo, hi) if d == 1 else (hi, lo)
        t = int(b["t"]) if "t" in b else None
        if (worst - p["liq"]) * d <= 0 and (p["liq"] - p["stop"]) * d >= 0:   # liquidation comes before the stop
            _track(p, hi, lo)
            return p["liq"], "liquidated", t
        if (worst - p["stop"]) * d <= 0:
            _track(p, hi, lo)
            level = op if op is not None and (op - p["stop"]) * d < 0 else p["stop"]   # gapped through the stop
            return level * (1 - d * slip), f"stop {p['stop_atr']:g} ATR hit", t
        if (best - p["target"]) * d >= 0:
            _track(p, hi, lo)
            return p["target"] * (1 - d * slip), f"target {p['target_atr']:g} ATR reached", t
        _track(p, hi, lo)
    return None


def _past_levels(p, mark, exit_px):
    """Safety net when no candles came back: the mark is already past the liquidation, stop or target."""
    d = _dir(p)
    if (mark - p["liq"]) * d <= 0 and (p["liq"] - p["stop"]) * d >= 0:
        return p["liq"], "liquidated", None
    if (mark - p["stop"]) * d <= 0:
        return min(exit_px, p["stop"]) if d == 1 else max(exit_px, p["stop"]), f"stop {p['stop_atr']:g} ATR hit", None
    if (mark - p["target"]) * d >= 0:
        return p["target"], f"target {p['target_atr']:g} ATR reached", None
    return None


def manage(st, s, hl, results, markets, now):
    hits = {(h["coin"], k): h for k, sc in results.get("scans", {}).items() for h in sc.get("hits", [])}
    now_ms = int(now.timestamp() * 1000)
    for p in list(st["positions"]):
        mk = markets.get(p["coin"]) or {}
        last = p.get("checked_ms", p["opened_ms"])
        # 1-minute candles from the one in progress at the last check (or the entry) through now. Dropping that
        # candle (as 15-minute candles did) skipped most of each quarter hour, so stops, targets and
        # liquidations touched between runs could go unseen.
        bars = hl.candles(p["coin"], "1m", last - 60_000, now_ms)
        if bars is not None and len(bars):
            bars = bars[bars["t"] >= last - 60_000]
            hit = _walk(p, bars, s.get("exit_slippage_bps", 0))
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
        if not hit:
            hit = _past_levels(p, mark, exit_px := (mk.get("impact_bid") if p["side"] == "long" else mk.get("impact_ask")) or mark)
        if hit:
            _close(st, s, p, hit[0], now, hit[1], hit[2], s.get("exit_slippage_bps") if hit[1] != "liquidated" else None)
            continue
        _track(p, mark, mark)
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


def _safe_leverage(top, mm, stop_frac, buffer):
    """The highest leverage up to `top` whose liquidation sits at least `buffer` stop distances from entry.
    A position's liquidation is (1/lev - mm) of the price away. None when even 1x is too close."""
    for lev in range(int(top), 0, -1):
        if 1 / lev - mm >= buffer * stop_frac:
            return lev
    return None


def _skip(st, now, coin, side, text):
    """One event per coin and side a day, so a setup that stays triggered doesn't fill the activity list."""
    day = now.date().isoformat()
    seen = st.setdefault("skips", {})
    if seen.get(f"{coin} {side}") != day:
        seen[f"{coin} {side}"] = day
        _event(st, now, "Skipped " + text)


def enter(st, s, results, markets, now):
    if not s["enabled"]:
        return
    held = {p["coin"] for p in st["positions"]}
    cool = now - dt.timedelta(hours=s["reentry_cooldown_hours"])
    held |= {c["coin"] for c in st["closed"] if dt.datetime.fromisoformat(c["exit_time"]) > cool}
    held |= {p["coin"] for p in st.get("mood_skips", [])}
    held |= {c["coin"] for c in st.get("mood_skips_closed", []) if dt.datetime.fromisoformat(c["exit_time"]) > cool}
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
            a, d = h["metrics"]["atr"], 1 if side == "long" else -1
            mm = 1 / (2 * int(mk.get("max_leverage") or 1))           # Hyperliquid maintenance margin
            top = max(1, min(int(s["leverage"]), int(mk.get("max_leverage") or 1)))
            lev = _safe_leverage(top, mm, s["stop_atr"] * a / fill, s.get("liq_buffer", 1.25))
            if not lev:
                _skip(st, now, coin, side, f"{coin} {side}: its {s['stop_atr']:g} ATR stop is {s['stop_atr'] * a / fill * 100:.1f}% away, "
                                           f"past where even 1x would be liquidated")
                held.add(coin)
                continue
            margin = float(s["margin_per_trade"])
            fee = margin * lev * s["taker_fee_bps"] / 10_000
            mf, mood = s.get("mood_filter") or {}, (results.get("sentiment") or {}).get("score")
            against = mf.get("on") and mood is not None and mood * d <= -float(mf.get("min_against", 10))
            if not against and margin + fee > st["cash"]:
                continue
            p = {"id": st["next_id"], "coin": coin, "setup": key, "side": side, "lev": lev,
                 "entry": fill, "size": margin * lev / fill, "margin": margin, "entry_fee": round(fee, 4),
                 "stop": fill - d * s["stop_atr"] * a, "target": fill + d * s["target_atr"] * a,
                 "liq": fill * (1 - d * (1 / lev - mm)), "stop_atr": s["stop_atr"], "target_atr": s["target_atr"],
                 "atr": a, "opened": now.isoformat(), "opened_ms": int(now.timestamp() * 1000),
                 "funding_paid": 0.0, "mark": fill, "why": h.get("insight"),
                 "label": f"{coin} {side} {lev}x", "at_entry": _entry_facts(h, mk, results)}
            if lev < top:
                p["lev_note"] = f"leverage lowered from {top}x to {lev}x so the stop comes before liquidation"
            if against:
                st["next_id"] += 1
                st.setdefault("mood_skips", []).append({**p, "shadow": True, "mood_skip": True, "mood_at_entry": mood,
                                                        "label": f"{coin} {side} {lev}x (skipped)"})
                held.add(coin)
                _event(st, now, f"Skipped {coin} {side}: the market mood ({mood:+d}) is against it. "
                                f"Following it on paper only, to record what it would have done")
                continue
            st["next_id"] += 1
            st["cash"] -= margin + fee
            st["positions"].append(p)
            held.add(coin)
            _event(st, now, f"Opened {p['label']} at {_px(fill)} with ${margin:,.0f} margin, "
                            f"stop {_px(p['stop'])}, target {_px(p['target'])} ({scan['label'].lower()} setup triggered)")


def step(hl, results, markets, now, settings=None, path=STATE_PATH, checkin=False):
    global LOG_DIR
    LOG_DIR = os.path.join(os.path.dirname(path) or ".", "logs")
    s = settings or load_settings()
    st = load_state(s, path)
    log = os.path.join(LOG_DIR, "perps_trades.jsonl")
    if st["closed"] and not os.path.exists(log):        # first run with the log: record earlier trades
        TL.append(log, [trade_row(c, c) for c in reversed(st["closed"])])
    if st["positions"]:
        manage(st, s, hl, results, markets, now)
    _manage_shadows(st, s, hl, results, markets, now)
    try:
        _manage_mood_skips(st, s, hl, results, markets, now)
    except Exception as e:
        print(f"mood skip shadow error: {type(e).__name__}: {e}")
    try:
        _mood_exits(st, s, results, markets, now)      # logs only; it never closes a position
    except Exception as e:
        print(f"mood exit shadow error: {type(e).__name__}: {e}")
    enter(st, s, results, markets, now)
    try:
        _run_checkin(st, s, results, markets, now, checkin)
    except Exception as e:      # a check-in must never stop the scan
        print(f"Claude check-in error: {type(e).__name__}: {e}")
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
