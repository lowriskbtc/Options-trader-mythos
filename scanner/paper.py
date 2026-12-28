"""Paper trading: simulated option trades on the scanner's setups. Never sends an order anywhere.

Each run:
  1. marks every open position from the option chain, and (in live-quote runs) closes
     the ones that hit the target, the stop, the time limit or lost their setup
  2. if paper trading is on, opens new positions on setups that just triggered
  3. records equity and writes docs/data/paper.json

Fills are conservative: buy at the ask, sell at the bid.
"""
import datetime as dt
import json
import math
import os

SETTINGS_PATH = "paper_settings.json"
STATE_PATH = "docs/data/paper.json"
LOG_DIR = "docs/data/logs"   # set by step() next to the state file
FEE_PER_CONTRACT = 0.03   # regulatory fees per contract, each side (Robinhood charges no commission)

DEFAULTS = {
    "enabled": False,
    "starting_cash": 10000,
    "max_open_positions": 5,
    "max_cost_per_trade": 500,      # dollars per entry; buys as many contracts as fit
    "enter_on": ["triggered"],       # statuses that open a trade
    "skip_earnings": True,           # no entries when earnings land before expiration
    "take_profit_pct": 50,
    "stop_loss_pct": 35,
    "exit_dte": 2,                   # close when this many days or fewer are left
    "exit_if_invalid": True,         # close when the setup turns invalid
    "reentry_cooldown_days": 3,      # no new trade on a ticker closed this recently
    # Claude reviews open positions and can close them early (see scanner/checkin.py)
    "claude_checkin": {"auto": True, "act": True, "min_confidence": 0.7, "times": ["11:30", "15:15"]},
}

LIVE_MODES = ("open", "monitor")     # runs with usable option quotes: entries and exits happen here


def load_settings(path=SETTINGS_PATH):
    s = dict(DEFAULTS)
    try:
        with open(path) as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    return s


def new_state(settings):
    return {"cash": float(settings["starting_cash"]), "starting_cash": float(settings["starting_cash"]),
            "next_id": 1, "positions": [], "closed": [], "equity": [], "events": []}


def load_state(settings, path=STATE_PATH):
    try:
        with open(path) as f:
            st = json.load(f)
        if "positions" in st and "cash" in st:
            return st
    except (OSError, ValueError):
        pass
    return new_state(settings)


def _num(x, default=0.0):
    try:
        x = float(x)
        return default if math.isnan(x) else x
    except (TypeError, ValueError):
        return default


def _quote(chain_df, symbol):
    """bid, ask, last for one contract from a chain DataFrame, or None."""
    if chain_df is None or chain_df.empty or "contractSymbol" not in chain_df:
        return None
    rows = chain_df[chain_df["contractSymbol"] == symbol]
    if rows.empty:
        return None
    r = rows.iloc[0]
    return {"bid": _num(r.get("bid")), "ask": _num(r.get("ask")), "last": _num(r.get("lastPrice"))}


def _event(state, now, text):
    state["events"].insert(0, {"t": now.isoformat(), "text": text})
    del state["events"][200:]


def trade_row(p, done):
    """One closed options trade, flattened for analysis (docs/data/logs/options_trades.jsonl)."""
    from . import tradelog as TL
    d = 1 if p["type"] == "call" else -1
    qty, entry, exitp = p["qty"], p["entry_price"], done["exit_price"]
    fees = FEE_PER_CONTRACT * qty * 2
    gross = (exitp - entry) * 100 * qty
    und0, und1 = p.get("entry_underlying"), p.get("underlying_last")
    opened = dt.datetime.fromisoformat(p["entry_time"])
    held = (dt.datetime.fromisoformat(done["exit_time"]) - opened).total_seconds() / 86400
    peak, trough = p.get("peak"), p.get("trough")
    return {
        "market": "options", "id": p["id"], "rules": (p.get("at_entry") or {}).get("rules"),
        "ticker": p["ticker"], "setup": p["scan"], "type": p["type"], "symbol": p["symbol"],
        "strike": p["strike"], "expiry": p["expiry"], "qty": qty,
        "opened": p["entry_time"], "closed": done["exit_time"], "hold_days": TL.rnd(held, 3),
        "dte_at_entry": (dt.date.fromisoformat(p["expiry"]) - opened.date()).days,
        "entry_price": entry, "exit_price": exitp, "fees": TL.rnd(fees, 2), "cost": p["cost"],
        "gross_pnl": TL.rnd(gross, 2), "net_pnl": done["pnl"], "pnl_pct": done["pnl_pct"],
        "win": done["pnl"] > 0, "reason": done["reason"], "exit_kind": _kind(done["reason"]),
        "underlying_entry": und0, "underlying_exit": und1,
        "underlying_move_pct": TL.rnd((und1 - und0) / und0 * 100 * d, 3) if und0 and und1 else None,
        "best_mark_pct": TL.rnd((peak - entry) / entry * 100, 2) if peak else None,
        "worst_mark_pct": TL.rnd((trough - entry) / entry * 100, 2) if trough else None,
        "weekend_holds": len(p.get("weekend_holds", [])),
        "weekend_hold_edge": TL.rnd(sum(done["pnl"] - w["pnl_if_sold_before"] for w in p.get("weekend_holds", [])), 2)
        if p.get("weekend_holds") else None,
        "features": p.get("at_entry") or {}, "why": p.get("why"),
    }


def _kind(reason):
    for k, v in (("target", "target"), ("stop", "stop"), ("expiry", "time"), ("expired", "expired"), ("invalid", "invalid")):
        if k in reason:
            return v
    return "other"


def _close(state, p, price, now, reason):
    fee = FEE_PER_CONTRACT * p["qty"]
    proceeds = price * 100 * p["qty"] - fee
    cost = p["cost"]
    pnl = proceeds - cost
    state["cash"] += proceeds
    state["positions"].remove(p)
    done = {**p, "exit_price": round(price, 2), "exit_time": now.isoformat(), "reason": reason,
            "pnl": round(pnl, 2), "pnl_pct": round(pnl / cost * 100, 1) if cost else 0.0}
    for k in ("bid", "ask", "mark", "mark_time"):
        done.pop(k, None)
    state["closed"].insert(0, done)
    if p.get("shadow"):           # a position Claude closed early, still followed under the rules
        return done
    try:
        from . import tradelog as TL
        TL.append(os.path.join(LOG_DIR, "options_trades.jsonl"), [trade_row(p, done)])
        TL.append(os.path.join(LOG_DIR, "options_weekend.jsonl"), [{
            "kind": "result", "t": now.isoformat(), "id": p["id"], "label": p["label"], "from_date": w["from_date"],
            "to_date": w["to_date"], "pnl_if_sold_before": w["pnl_if_sold_before"], "final_pnl": done["pnl"],
            "hold_edge": round(done["pnl"] - w["pnl_if_sold_before"], 2), "exit_reason": reason} for w in p.get("weekend_holds", [])])
    except Exception as e:
        print(f"trade log failed: {type(e).__name__}: {e}")
    _event(state, now, f"Sold {p['qty']} {p['label']} at ${price:.2f}: {reason}, "
                       f"{'+' if pnl >= 0 else '−'}${abs(pnl):,.2f} ({'+' if pnl >= 0 else '−'}{abs(done['pnl_pct']):.1f}%)")
    return done


def _market_open(now):
    from .calendar import market_open
    return market_open(now)            # now is Eastern time


def _checkin_facts(state, results, settings, now):
    """What Claude sees for each open position."""
    hits = _hits(results)
    out = {}
    for p in state["positions"]:
        d = 1 if p["type"] == "call" else -1
        bid, entry = p.get("bid"), p["entry_price"]
        und0, und1 = p.get("entry_underlying"), p.get("underlying_last")
        h = hits.get(p["ticker"])
        m = (h[2].get("metrics") if h and h[0] == p["scan"] else None) or {}
        pct = lambda v: None if v is None else round((v - entry) / entry * 100, 1)
        out[str(p["id"])] = {
            "id": str(p["id"]), "position": f"{p['qty']} x {p['label']}", "setup": p["scan"], "direction": p["type"],
            "entry_price": entry, "bid": bid, "ask": p.get("ask"), "exit_now": bid,
            "quote_time": p.get("mark_time"), "market_open_now": _market_open(now),
            "quote_note": "no fresh quote: these are the last real bid and ask" if p.get("quote_missing_at") else None,
            "pnl_pct_if_closed_now": pct(bid), "best_pct_so_far": pct(p.get("peak")), "worst_pct_so_far": pct(p.get("trough")),
            "days_held": round((now - dt.datetime.fromisoformat(p["entry_time"])).total_seconds() / 86400, 2),
            "days_to_expiry": (dt.date.fromisoformat(p["expiry"]) - now.date()).days,
            "rules": {"take_profit_pct": settings["take_profit_pct"], "stop_loss_pct": settings["stop_loss_pct"],
                      "exit_days_before_expiry": settings["exit_dte"], "exit_if_setup_breaks": settings["exit_if_invalid"]},
            "stock_at_entry": und0, "stock_now": und1,
            "stock_move_pct_in_trade_direction": round((und1 - und0) / und0 * 100 * d, 2) if und0 and und1 else None,
            "setup_status_now": h[2].get("status") if h and h[0] == p["scan"] else "no longer on the scan list",
            "setup_note_now": h[2].get("status_note") if h and h[0] == p["scan"] else None,
            "rsi_14": m.get("rsi"), "sma20": m.get("sma20"), "sma50": m.get("sma50"),
            "trigger_level": m.get("next_high20") if p["scan"] == "breakout" else m.get("next_low20") if p["scan"] == "breakdown" else m.get("sma20"),
            "why_bought": p.get("why"),
            "market_mood": (results.get("sentiment") or {}).get("summary"),
            "market_mood_at_entry": (p.get("at_entry") or {}).get("mood_label"),
        }
    return out


def _run_checkin(state, settings, results, mode, now, force):
    from . import checkin
    cs = checkin.settings_of(settings)
    can_act = mode in LIVE_MODES and _market_open(now)
    if not checkin.due(state, cs, now, "options", force, can_act):
        return
    facts = _checkin_facts(state, results, settings, now)
    try:
        decisions = checkin.ask(list(facts.values()))
    except Exception as e:
        print(f"Claude check-in failed: {type(e).__name__}: {e}")
        return
    if not decisions:
        print("Claude check-in skipped: no ANTHROPIC_API_KEY or no answer")
        return

    def close(p, reason):
        return _close(state, p, p["bid"], now, reason) if (p.get("bid") or 0) > 0 else None

    rows = checkin.apply(state, decisions, facts, cs, now, "options", close, can_act, LOG_DIR)
    acted = [r for r in rows if r["acted"]]
    _event(state, now, f"Claude checked {len(rows)} position{'s' if len(rows) != 1 else ''}: "
                       + (f"closed {', '.join(r['label'] for r in acted)}" if acted else "holding all")
                       + ("" if can_act else " (market closed: advice only)"))
    print(f"Claude check-in: {len(rows)} reviewed, {len(acted)} closed")


def _manage_shadows(state, settings, provider, results, mode, now, underlying):
    """Keep following positions Claude closed early, under the normal rules, to score the call."""
    if not state.get("shadows"):
        return
    from . import checkin
    tmp = {"positions": state["shadows"], "closed": [], "cash": 0.0, "events": []}
    manage(tmp, settings, provider, results, mode, now, underlying)
    for done in tmp["closed"]:
        checkin.shadow_done(done, "options", now, LOG_DIR)
    state["shadows"] = tmp["positions"]


def _hits(results):
    """{ticker: (scan key, hit)} for the latest scan, first match wins."""
    out = {}
    for key, scan in (results.get("scans") or {}).items():
        for h in scan.get("hits", []):
            out.setdefault(h["ticker"], (key, scan.get("side"), h))
    return out


def _intrinsic(p, underlying):
    if underlying is None:
        return 0.0
    return max(0.0, underlying - p["strike"]) if p["type"] == "call" else max(0.0, p["strike"] - underlying)


def manage(state, settings, provider, results, mode, now, underlying):
    """Mark open positions and close the ones that meet an exit rule."""
    today = now.date()
    hits = _hits(results)
    chains = {}
    for p in list(state["positions"]):
        exp = dt.date.fromisoformat(p["expiry"])
        und = underlying.get(p["ticker"])
        if today > exp:   # expired without an exit: settle at intrinsic value
            _close(state, p, _intrinsic(p, und if und is not None else p.get("underlying_last")), now, "expired")
            continue
        key = (p["ticker"], p["expiry"])
        if key not in chains:
            calls, puts = provider.chain(p["ticker"], p["expiry"])
            chains[key] = {"call": calls, "put": puts}
        q = _quote(chains[key][p["type"]], p["symbol"])
        if und is not None:
            p["underlying_last"] = round(und, 2)
        if q and not q["bid"] and not q["ask"]:
            # Yahoo sends a 0 bid and a 0 ask when it has no quote (often before the open): keep the last real one
            p["quote_missing_at"] = now.isoformat()
            q = None
        if q:
            p.pop("quote_missing_at", None)
            live = q["bid"] > 0 and q["ask"] > 0
            p["bid"], p["ask"] = q["bid"], q["ask"]
            p["mark"] = round((q["bid"] + q["ask"]) / 2, 3) if live else (q["last"] or p.get("mark", p["entry_price"]))
            p["mark_time"] = now.isoformat()
            p["peak"] = max(p.get("peak", p["entry_price"]), p["mark"])
            p["trough"] = min(p.get("trough", p["entry_price"]), p["mark"])
        if mode not in LIVE_MODES or not q or q["bid"] <= 0 or not _market_open(now):
            continue      # exits only on live quotes during market hours
        _track_weekend(p, q["bid"], now)
        gain = (q["bid"] - p["entry_price"]) / p["entry_price"] * 100
        dte = (exp - today).days
        h = hits.get(p["ticker"])
        reason = None
        if gain >= settings["take_profit_pct"]:
            reason = f"target +{settings['take_profit_pct']:g}% reached"
        elif gain <= -settings["stop_loss_pct"]:
            reason = f"stop −{settings['stop_loss_pct']:g}% hit"
        elif dte <= settings["exit_dte"]:
            reason = f"{dte} days to expiry"
        elif settings["exit_if_invalid"] and h and h[2].get("status") == "invalid" and h[0] == p["scan"]:
            reason = "setup turned invalid"
        if reason:
            _close(state, p, q["bid"], now, reason)


def _track_weekend(p, bid, now):
    """Remember each day's last bid. On the first check after a weekend or holiday, record what
    selling before the break would have made and how much the price moved across it
    (docs/data/logs/options_weekend.jsonl). When the trade closes, a "result" row compares its final
    P&L with selling before each break it was held through."""
    if p.get("shadow"):
        return
    today = now.date().isoformat()
    eod = p.get("eod")
    if eod and eod["date"] != today:
        days = (now.date() - dt.date.fromisoformat(eod["date"])).days
        if days >= 2:
            rec = {"from_date": eod["date"], "from_bid": eod["bid"], "to_date": today, "to_bid": bid, "calendar_days": days,
                   "pnl_if_sold_before": round(eod["bid"] * 100 * p["qty"] - FEE_PER_CONTRACT * p["qty"] - p["cost"], 2),
                   "gap_change_usd": round((bid - eod["bid"]) * 100 * p["qty"], 2)}
            p.setdefault("weekend_holds", []).append(rec)
            try:
                from . import tradelog as TL
                TL.append(os.path.join(LOG_DIR, "options_weekend.jsonl"),
                          [{"kind": "gap", "t": now.isoformat(), "id": p["id"], "label": p["label"], **rec}])
            except Exception as e:
                print(f"weekend log failed: {type(e).__name__}")
    p["eod"] = {"date": today, "bid": bid, "t": now.isoformat()}


def _entry_facts(h, c, mood=None):
    """The numbers behind an entry, kept with the trade so the rules can be tuned from results."""
    from . import config as C
    from .sentiment import brief
    m = h.get("metrics") or {}
    r = lambda v, n=3: None if v is None else round(float(v), n)
    return {"rules": C.RULES, "spread_pct": r(c.get("spread_pct"), 1), "open_interest": c.get("open_interest"),
            "iv": c.get("iv"), "dte": c.get("dte"), "rsi": r(m.get("rsi"), 1), "vol_ratio": r(m.get("vol_ratio")),
            "bb_rank": r(m.get("bb_rank"), 1), "gap_pct": r((h.get("live") or {}).get("gap_pct"), 2),
            "status_note": h.get("status_note"), **brief(mood)}


def enter(state, settings, provider, results, mode, now):
    """Open positions on setups whose status is in settings['enter_on']."""
    if not settings["enabled"] or mode not in LIVE_MODES or not _market_open(now):
        return
    from . import contracts as K
    held = {p["ticker"] for p in state["positions"]}
    cool = now - dt.timedelta(days=settings["reentry_cooldown_days"])
    held |= {c["ticker"] for c in state["closed"] if dt.datetime.fromisoformat(c["exit_time"]) > cool}
    today = now.date()
    for key, scan in (results.get("scans") or {}).items():
        side = scan.get("side")
        for h in scan.get("hits", []):
            if len(state["positions"]) >= settings["max_open_positions"]:
                return
            t = h["ticker"]
            if t in held or h.get("status") not in settings["enter_on"]:
                continue
            if settings["skip_earnings"] and h.get("earnings_before_exp"):
                continue
            # fresh quotes for the contracts this setup picked
            best = None
            price = (h.get("live") or {}).get("price") or h["metrics"]["price"]
            for expiry in sorted({c["expiry"] for c in h.get("contracts", [])}):
                calls, puts = provider.chain(t, expiry)
                df = calls if side == "call" else puts
                if df is None or df.empty:
                    continue
                exp = dt.date.fromisoformat(expiry)
                strikes = K.pick_strikes(df["strike"].tolist(), price, side)
                for c in K.evaluate(df, strikes, side, expiry, (exp - today).days, None, exp):
                    if c["passes"] and (best is None or c["spread_pct"] < best["spread_pct"]):
                        best = c
            if not best:
                continue
            ask = best["ask"]
            qty = int(settings["max_cost_per_trade"] // (ask * 100 + FEE_PER_CONTRACT)) if ask > 0 else 0
            cost = qty * (ask * 100 + FEE_PER_CONTRACT)
            if qty < 1 or cost > state["cash"]:
                continue
            label = f"{t} ${best['strike']:g} {side} {best['expiry'][5:].replace('-', '/')}"
            p = {"id": state["next_id"], "ticker": t, "scan": key, "type": side, "symbol": best["symbol"],
                 "strike": best["strike"], "expiry": best["expiry"], "qty": qty, "label": label,
                 "entry_price": ask, "entry_time": now.isoformat(), "entry_underlying": round(price, 2),
                 "cost": round(cost, 2), "bid": best["bid"], "ask": ask, "mark": best["mid"], "mark_time": now.isoformat(),
                 "peak": ask, "underlying_last": round(price, 2), "why": h.get("insight"),
                 "at_entry": _entry_facts(h, best, results.get("sentiment"))}
            state["next_id"] += 1
            state["cash"] -= cost
            state["positions"].append(p)
            held.add(t)
            _event(state, now, f"Bought {qty} {label} at ${ask:.2f} (${cost:,.2f}), {key} setup triggered at ${price:.2f}")


def equity(state):
    return state["cash"] + sum(p.get("mark", p["entry_price"]) * 100 * p["qty"] for p in state["positions"])


def step(provider, results, mode, now, settings=None, state_path=STATE_PATH, checkin=False):
    global LOG_DIR
    LOG_DIR = os.path.join(os.path.dirname(state_path) or ".", "logs")
    settings = settings or load_settings()
    state = load_state(settings, state_path)
    log = os.path.join(LOG_DIR, "options_trades.jsonl")
    if state["closed"] and not os.path.exists(log):      # first run with the log: record earlier trades
        from . import tradelog as TL
        TL.append(log, [trade_row(c, c) for c in reversed(state["closed"])])
    if not settings["enabled"] and not state["positions"] and not state["closed"]:
        state["settings"] = settings
        _write(state, state_path)
        return state
    tickers = sorted({p["ticker"] for p in state["positions"] + state.get("shadows", [])})
    underlying = {s: v[0] for s, v in (provider.live_prices(tickers) if tickers else {}).items()}
    for h in _hits(results).values():
        lp = (h[2].get("live") or {}).get("price")
        if lp:
            underlying.setdefault(h[2]["ticker"], lp)
    manage(state, settings, provider, results, mode, now, underlying)
    _manage_shadows(state, settings, provider, results, mode, now, underlying)
    enter(state, settings, provider, results, mode, now)
    try:
        _run_checkin(state, settings, results, mode, now, checkin)
    except Exception as e:      # a check-in must never stop the scan
        print(f"Claude check-in error: {type(e).__name__}: {e}")
    eq = round(equity(state), 2)
    if not state["equity"] or state["equity"][-1]["equity"] != eq or mode in LIVE_MODES:
        state["equity"].append({"t": now.isoformat(), "equity": eq})
        del state["equity"][:-500]
    state["settings"] = settings
    state["updated_at"] = now.isoformat()
    state["mode"] = mode
    _write(state, state_path)
    return state


def _write(state, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(state, f, separators=(",", ":"))


def toggle(action, settings_path=SETTINGS_PATH, state_path=STATE_PATH):
    """on / off / reset, from the paper workflow."""
    s = load_settings(settings_path)
    if action in ("on", "off"):
        s["enabled"] = action == "on"
    with open(settings_path, "w") as f:
        json.dump(s, f, indent=2)
        f.write("\n")
    if action == "reset":
        st = new_state(s)
        st["settings"] = s
        _write(st, state_path)
    elif os.path.exists(state_path):
        st = load_state(s, state_path)
        st["settings"] = s
        _event(st, dt.datetime.now(dt.timezone.utc), "Paper trading turned " + action)
        _write(st, state_path)
    print(f"paper trading: {action} (enabled={s['enabled']})")


if __name__ == "__main__":
    import sys
    toggle(sys.argv[1] if len(sys.argv) > 1 else "status")
