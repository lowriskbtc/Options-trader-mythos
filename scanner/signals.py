"""Signal log for the stock options scanner: every setup flagged, traded or not, and what the stock did next.

  log()    writes to options_signals.jsonl when a setup is first seen (a new "episode" after 4 days
           away) and whenever its status changes during the day (ready -> triggered, gapped, invalid),
           with the setup numbers, the best contract's quote, and whether paper trading bought.
  label()  in the after-close run, for signals at least 15 calendar days old, writes to
           options_labels.jsonl the stock's direction-adjusted return after 1, 3, 5 and 10 trading
           days and its best and worst move over those 10 days (calls count up moves, puts down).
           Join the two files on "sid".
"""
import datetime as dt
import os

from . import tradelog as TL

EPISODE_GAP_DAYS = 4
LABEL_AFTER_DAYS = 15
CHECKS_D = (1, 3, 5, 10)
MAX_LABELS_PER_RUN = 40


def _paths(log_dir):
    return (os.path.join(log_dir, "options_signals.jsonl"), os.path.join(log_dir, "options_labels.jsonl"),
            os.path.join(log_dir, "options_signal_state.json"))


def _features(h):
    m, live = h.get("metrics") or {}, h.get("live") or {}
    px = m.get("price")
    pct = lambda lv: TL.rnd((px - lv) / lv * 100, 3) if px and lv else None
    passing = [c for c in h.get("contracts", []) if c.get("passes")]
    best = min(passing or h.get("contracts", []) or [{}], key=lambda c: c.get("spread_pct") or 1e9)
    return {"close": px, "live": live.get("price"), "gap_pct": TL.rnd(live.get("gap_pct"), 3),
            "rsi": TL.rnd(m.get("rsi"), 2), "bb_rank": TL.rnd(m.get("bb_rank"), 1), "bb_width": TL.rnd(m.get("bb_width"), 5),
            "vol_ratio": TL.rnd(m.get("vol_ratio")), "avg_volume": TL.rnd(m.get("avg_volume"), 0),
            "change_pct": TL.rnd(m.get("change_pct"), 3), "dist_sma20_pct": pct(m.get("sma20")),
            "dist_sma50_pct": pct(m.get("sma50")), "dist_high20_pct": pct(m.get("high20")), "dist_low20_pct": pct(m.get("low20")),
            "liquid_contracts": h.get("liquid_contracts"), "earnings_before_exp": h.get("earnings_before_exp"),
            "contract": {k: best.get(k) for k in ("strike", "expiry", "dte", "bid", "ask", "spread_pct", "open_interest", "iv", "volume", "passes")} if best else None}


def log(results, mode, now, bought=(), log_dir=TL.LOG_DIR):
    """bought: tickers that paper trading bought on this run."""
    from . import config as C
    sig_path, _, state_path = _paths(log_dir)
    st = TL.load_json(state_path, {"next_id": 1, "open": {}, "pending": []})
    today = now.date().isoformat()
    from .sentiment import brief
    mood = brief(results.get("sentiment"))
    rows = []
    for key, scan in (results.get("scans") or {}).items():
        for h in scan.get("hits", []):
            t, status = h["ticker"], h.get("status") or "ready"
            k = f"{t}:{key}"
            ep = st["open"].get(k)
            new = not ep or (now.date() - dt.date.fromisoformat(ep["last_day"])).days > EPISODE_GAP_DAYS
            if new:
                ep = {"episode": st["next_id"], "first_day": today, "status": None}
            ep["last_day"] = today
            st["open"][k] = ep
            if not new and ep["status"] == status:
                continue
            sid = st["next_id"]
            st["next_id"] += 1
            f = _features(h)
            rows.append({"sid": sid, "episode": ep["episode"], "event": "seen" if new else status, "status": status,
                         "t": now.isoformat(), "day": today, "mode": mode, "rules": C.RULES, "ticker": t, "setup": key,
                         "side": scan.get("side"), "bought": t in bought, "note": h.get("status_note"), **f, **mood})
            ep["status"] = status
            price = f["live"] or f["close"]
            if price and rows[-1]["event"] in ("seen", "triggered"):
                st["pending"].append({"sid": sid, "ticker": t, "side": scan.get("side"), "day": today, "price": price})
    st["open"] = {k: v for k, v in st["open"].items()
                  if (now.date() - dt.date.fromisoformat(v["last_day"])).days <= EPISODE_GAP_DAYS}
    TL.append(sig_path, rows)
    TL.save_json(state_path, st)
    return rows


def outcome(pend, df):
    """Direction-adjusted stats from the daily bars after the signal day."""
    d = 1 if pend["side"] == "call" else -1
    px = pend["price"]
    after = df[df.index.date > dt.date.fromisoformat(pend["day"])].head(max(CHECKS_D))
    if not len(after):
        return None
    out = {"sid": pend["sid"], "ticker": pend["ticker"], "side": pend["side"], "days": int(len(after))}
    for n in CHECKS_D:
        if len(after) >= n:
            out[f"ret_{n}d_pct"] = TL.rnd((float(after["Close"].iloc[n - 1]) - px) / px * 100 * d, 3)
    hi, lo = float(after["High"].max()), float(after["Low"].min())
    best, worst = ((hi - px), (lo - px)) if d == 1 else ((px - lo), (px - hi))
    out.update({"mfe_pct": TL.rnd(best / px * 100, 3), "mae_pct": TL.rnd(worst / px * 100, 3)})
    return out


def label(provider, now, log_dir=TL.LOG_DIR, max_n=MAX_LABELS_PER_RUN):
    _, lab_path, state_path = _paths(log_dir)
    st = TL.load_json(state_path, {"next_id": 1, "open": {}, "pending": []})
    due = [p for p in st["pending"] if (now.date() - dt.date.fromisoformat(p["day"])).days >= LABEL_AFTER_DAYS][:max_n]
    if not due:
        return []
    bars = provider.bars(sorted({p["ticker"] for p in due}), period="3mo")
    rows, done = [], set()
    for p in due:
        df = bars.get(p["ticker"])
        r = outcome(p, df) if df is not None and len(df) else None
        if r and r["days"] >= max(CHECKS_D):
            r["labeled"] = now.isoformat()
            rows.append(r)
            done.add(p["sid"])
        elif (now.date() - dt.date.fromisoformat(p["day"])).days > 45:
            done.add(p["sid"])
    st["pending"] = [p for p in st["pending"] if p["sid"] not in done]
    TL.append(lab_path, rows)
    TL.save_json(state_path, st)
    return rows
