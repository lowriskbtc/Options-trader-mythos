"""Signal log for perps: every setup the scanner flags, traded or not, and what price did next.

Each run:
  log()    writes a row to perps_signals.jsonl when a setup is first seen (a new "episode" after
           3 hours away) and again whenever its status changes (ready -> triggered, -> invalid...),
           with the numbers the scanner saw at that moment and whether paper trading entered.
  label()  for signals at least 48 hours old, pulls the 1-hour candles that followed and writes to
           perps_labels.jsonl: direction-adjusted returns at 4/12/24/48 hours (in % and in ATRs),
           the best and worst move, and whether +3 ATR (the paper target) or -1.5 ATR (the paper
           stop) came first. Join the two files on "sid".
"""
import os

from scanner import tradelog as TL

EPISODE_GAP_MS = 3 * 3_600_000
HORIZON_H = 48
CHECKS_H = (4, 12, 24, 48)
TARGET_ATR, STOP_ATR = 3.0, 1.5
MAX_LABELS_PER_RUN = 15


def _paths(log_dir):
    return (os.path.join(log_dir, "perps_signals.jsonl"), os.path.join(log_dir, "perps_labels.jsonl"),
            os.path.join(log_dir, "perps_signal_state.json"))


def _features(key, scan, h, mk, mood):
    m, live = h["metrics"], h.get("live") or {}
    atr = m.get("atr") or None
    px = live.get("mid") or m["price"]
    rel = lambda lv: TL.rnd((px - lv) / atr, 3) if atr and lv else None
    return {"price": px, "atr": atr, "atr_pct": TL.rnd(m.get("atr_pct")), "rsi": TL.rnd(m.get("rsi"), 2),
            "bb_rank": TL.rnd(m.get("bb_rank"), 1), "vol_ratio": TL.rnd(m.get("vol_ratio")),
            "dist_sma20_atr": rel(m.get("sma20")), "dist_sma50_atr": rel(m.get("sma50")),
            "dist_high20_atr": rel(m.get("high20")), "dist_low20_atr": rel(m.get("low20")),
            "past_trigger_atr": TL.rnd(h.get("past_trigger_atr"), 3), "change_24h_pct": TL.rnd(m.get("change_pct"), 3),
            "funding_apr_pct": TL.rnd((mk.get("funding_hr") or 0) * 24 * 365 * 100, 2),
            "oi_usd": TL.rnd(mk.get("oi_usd"), 0), "vol24_usd": TL.rnd(mk.get("vol24_usd"), 0),
            "max_leverage": mk.get("max_leverage"), "spread_bps": TL.rnd(live.get("spread_bps"), 2),
            "mood": mood.get("score"), "mood_label": mood.get("label"),
            "mood_parts": mood.get("parts"), "btc_change_24h_pct": TL.rnd(((mood.get("btc") or {}).get("change_24h_pct")), 3)}


def log(results, markets, now, entered=(), log_dir=TL.LOG_DIR):
    """entered: coins that paper trading opened on this run."""
    from . import config as C
    sig_path, _, state_path = _paths(log_dir)
    st = TL.load_json(state_path, {"next_id": 1, "open": {}, "pending": []})
    now_ms = int(now.timestamp() * 1000)
    mood = results.get("sentiment") or {}
    rows = []
    for key, scan in (results.get("scans") or {}).items():
        for h in scan.get("hits", []):
            coin, status = h["coin"], h.get("status") or "ready"
            k = f"{coin}:{key}"
            ep = st["open"].get(k)
            new = not ep or now_ms - ep["last_ms"] > EPISODE_GAP_MS
            if new:
                ep = {"episode": st["next_id"], "first_ms": now_ms, "status": None}
            ep["last_ms"] = now_ms
            st["open"][k] = ep
            if not new and ep["status"] == status:
                continue
            event = "seen" if new else status
            sid = st["next_id"]
            st["next_id"] += 1
            f = _features(key, scan, h, markets.get(coin) or {}, mood)
            rows.append({"sid": sid, "episode": ep["episode"], "event": event, "status": status,
                         "t": now.isoformat(), "t_ms": now_ms, "rules": C.RULES, "coin": coin, "setup": key,
                         "side": scan.get("side"), "entered": coin in entered,
                         "note": h.get("status_note"), **f})
            ep["status"] = status
            if f["atr"] and event in ("seen", "triggered"):
                st["pending"].append({"sid": sid, "coin": coin, "side": scan.get("side"), "t_ms": now_ms,
                                      "price": f["price"], "atr": f["atr"]})
    st["open"] = {k: v for k, v in st["open"].items() if now_ms - v["last_ms"] <= EPISODE_GAP_MS}
    TL.append(sig_path, rows)
    TL.save_json(state_path, st)
    return rows


def outcome(pend, bars):
    """Direction-adjusted forward stats for one signal from the 1h candles after it."""
    d = 1 if pend["side"] == "long" else -1
    px, atr = pend["price"], pend["atr"]
    bars = bars[bars["t"] >= pend["t_ms"]].copy()          # whole candles after the signal only
    bars = bars[bars["t"] < pend["t_ms"] + HORIZON_H * 3_600_000]
    if bars is None or not len(bars):
        return None
    out = {"sid": pend["sid"], "coin": pend["coin"], "side": pend["side"], "horizon_h": HORIZON_H,
           "bars": int(len(bars))}
    for hrs in CHECKS_H:
        b = bars[bars["t"] <= pend["t_ms"] + hrs * 3_600_000]
        if len(b):
            mv = (float(b["Close"].iloc[-1]) - px) * d
            out[f"ret_{hrs}h_pct"] = TL.rnd(mv / px * 100, 3)
            out[f"ret_{hrs}h_atr"] = TL.rnd(mv / atr, 3)
    first = None
    for _, b in bars.iterrows():
        up, down = (float(b["High"]) - px) * d, (float(b["Low"]) - px) * d
        if d == -1:
            up, down = down, up
        if down <= -STOP_ATR * atr:            # same candle: the stop counts first
            first = ("stop", (int(b["t"]) - pend["t_ms"]) / 3_600_000)
            break
        if up >= TARGET_ATR * atr:
            first = ("target", (int(b["t"]) - pend["t_ms"]) / 3_600_000)
            break
    hi, lo = float(bars["High"].max()), float(bars["Low"].min())
    best, worst = ((hi - px), (lo - px)) if d == 1 else ((px - lo), (px - hi))
    out.update({"mfe_atr": TL.rnd(best / atr, 3), "mae_atr": TL.rnd(worst / atr, 3),
                "mfe_pct": TL.rnd(best / px * 100, 3), "mae_pct": TL.rnd(worst / px * 100, 3),
                "first_hit": first[0] if first else "neither", "hit_hours": TL.rnd(max(0.0, first[1]), 2) if first else None,
                "target_atr": TARGET_ATR, "stop_atr": STOP_ATR})
    return out


def label(hl, now, log_dir=TL.LOG_DIR, max_n=MAX_LABELS_PER_RUN):
    _, lab_path, state_path = _paths(log_dir)
    st = TL.load_json(state_path, {"next_id": 1, "open": {}, "pending": []})
    now_ms = int(now.timestamp() * 1000)
    due = [p for p in st["pending"] if now_ms - p["t_ms"] >= (HORIZON_H + 1) * 3_600_000][:max_n]
    rows, done = [], set()
    for p in due:
        try:
            bars = hl.candles(p["coin"], "1h", p["t_ms"] - 3_600_000, p["t_ms"] + (HORIZON_H + 1) * 3_600_000)
            r = outcome(p, bars) if bars is not None else None
        except Exception as e:
            print(f"label failed for {p['coin']}: {type(e).__name__}")
            r = None
        if r:
            r["labeled"] = now.isoformat()
            rows.append(r)
            done.add(p["sid"])
        elif now_ms - p["t_ms"] > 7 * 86_400_000:     # give up after a week (delisted, no data)
            done.add(p["sid"])
    st["pending"] = [p for p in st["pending"] if p["sid"] not in done]
    TL.append(lab_path, rows)
    TL.save_json(state_path, st)
    return rows
