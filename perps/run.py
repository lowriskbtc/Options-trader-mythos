"""Scan Hyperliquid perps and step the perps paper account.

    python -m perps.run            # live data
    python -m perps.run --mock     # sample data, no network
"""
import argparse
import datetime as dt
import json
import os
import sys

import math


def clean(o):
    """JSON-safe, keeping 6 significant digits: hourly funding and sub-cent coins need them."""
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else float(f"{o:.6g}")
    if isinstance(o, (dt.date, dt.datetime)):
        return o.isoformat()
    return o
from . import config as C
from . import paper, reads, sentiment, signals
from scanner import tradelog as TL
from .hl import HL, MockHL, INTERVAL_MS
from .setups import ORDER, SCANS, past_trigger_atr, snapshot, status


def history(df, n=48):
    c = df["Close"]
    tail = slice(-n, None)
    r = lambda s: [None if v != v else float(f"{v:.6g}") for v in s.iloc[tail]]
    return {"t": [int(x) for x in df["t"].iloc[tail]], "close": r(c),
            "sma20": r(c.rolling(20).mean()), "sma50": r(c.rolling(50).mean()),
            "volume": [float(f"{v:.4g}") for v in df["Volume"].iloc[tail]]}


def scan(hl, now, prev_history=None, fng=None):
    errors = []
    snaps = {}
    mk_all = hl.markets()
    markets = {m["coin"]: m for m in mk_all}
    liquid = sorted((m for m in mk_all if not m["delisted"] and (m["vol24_usd"] or 0) >= C.MIN_VOLUME_USD),
                    key=lambda m: -m["vol24_usd"])[:C.MAX_MARKETS]
    coins = list(dict.fromkeys([m["coin"] for m in liquid] + [c for c in C.ALWAYS if c in markets]))
    now_ms = int(now.timestamp() * 1000)
    step = INTERVAL_MS[C.INTERVAL]
    scans = {k: [] for k in SCANS}
    scanned = 0
    for coin in coins:
        try:
            df = hl.candles(coin, C.INTERVAL, now_ms - (C.BARS + 2) * step, now_ms)
        except Exception as e:
            errors.append(f"{coin}: {e}")
            continue
        if df is None:
            continue
        df = df[df["T"] < now_ms]          # finished candles only
        m = snapshot(df)
        if not m:
            continue
        scanned += 1
        snaps[coin] = m
        mk = markets[coin]
        for key, spec in SCANS.items():
            ok, checks = spec["fn"](m, mk)
            if ok:
                scans[key].append({"coin": coin, "metrics": m, "history": history(df),
                                   "checks": [{"label": l, "ok": bool(v)} for l, v in checks]})
    # live price, spread and status for the hits only
    out = {}
    for key, hits in scans.items():
        for h in hits:
            mk = markets[h["coin"]]
            try:
                bk = hl.book(h["coin"]) or {}
            except Exception:
                bk = {}
            mid = bk.get("mid") or mk["mid"] or mk["mark"]
            h["live"] = {"mid": mid, "spread_bps": bk.get("spread_bps"), "funding_hr": mk["funding_hr"],
                         "oi_usd": mk["oi_usd"], "vol24_usd": mk["vol24_usd"], "max_leverage": mk["max_leverage"],
                         "change_24h_pct": (mid / mk["prev_day"] - 1) * 100 if mk.get("prev_day") else None}
            h["status"], h["status_note"] = status(key, h["metrics"], mid)
            if h["status"] in ("ready", "triggered") and (bk.get("spread_bps") or 0) > C.MAX_SPREAD_BPS:
                h["wide_spread"] = True
            h["past_trigger_atr"] = past_trigger_atr(key, h["metrics"], mid)
        hits.sort(key=lambda h: (ORDER[h["status"]], -h["past_trigger_atr"]))
        out[key] = {"label": SCANS[key]["label"], "side": SCANS[key]["side"], "hits": hits}
    return {"generated_at": now.isoformat(), "interval": C.INTERVAL, "data_source": hl.name,
            "sample": isinstance(hl, MockHL), "universe_size": len(coins), "scanned": scanned,
            "markets_total": len(mk_all), "markets_liquid": len(liquid),
            "top_volume": [[m["coin"], round(m["vol24_usd"] or 0)] for m in sorted(mk_all, key=lambda m: -(m["vol24_usd"] or 0))[:8]],
            "scans": out, "errors": errors[:20],
            "sentiment": sentiment.compute(mk_all, snaps, now, prev_history, fng),
            "rsi_bands": {k: [getattr(C, n)["rsi_min"], getattr(C, n)["rsi_max"]] for k, n in
                          [("breakout_long", "BREAKOUT"), ("pullback_long", "PULLBACK"), ("breakdown_short", "BREAKDOWN"), ("rally_short", "RALLY")]},
            "watch": C.WATCH,
            "criteria": {
                "base": [f"Hyperliquid perps with over ${C.MIN_VOLUME_USD / 1e6:.0f}M traded in 24 hours (top {C.MAX_MARKETS}), plus {', '.join(C.ALWAYS)}",
                         "Judged on finished 1-hour candles; distances in ATRs (a typical hour's range)"],
                "breakout_long": ["Above the 50-hour MA", f"Within {C.BREAKOUT['max_dist_atr']:g} ATR under the 20-hour high", "Bands squeezed", "Volume rising", f"RSI {C.BREAKOUT['rsi_min']}–{C.BREAKOUT['rsi_max']}"],
                "pullback_long": ["Uptrend: 20-hour MA over the 50-hour MA", f"Within {C.PULLBACK['band_atr']:g} ATR of the 20-hour MA", f"RSI {C.PULLBACK['rsi_min']}–{C.PULLBACK['rsi_max']}", "Lighter volume"],
                "breakdown_short": ["Below the 50-hour MA", f"Within {C.BREAKDOWN['max_dist_atr']:g} ATR over the 20-hour low", "Bands squeezed", "Volume rising", f"RSI {C.BREAKDOWN['rsi_min']}–{C.BREAKDOWN['rsi_max']}"],
                "rally_short": ["Downtrend: 20-hour MA under the 50-hour MA", f"Within {C.RALLY['band_atr']:g} ATR of the 20-hour MA", f"RSI {C.RALLY['rsi_min']}–{C.RALLY['rsi_max']}", "Lighter volume"],
                "status": [f"Triggered: through the level by up to {C.WATCH['chase_atr']:g} ATR", f"Gapped past: more than {C.WATCH['chase_atr']:g} ATR through",
                           "Invalid: lost the 50-hour MA, or broke well through the 20-hour MA on a pullback or rally"],
            }}, markets


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--checkin", action="store_true", help="Claude reviews open paper positions now")
    ap.add_argument("--out", default=C.OUTPUT_PATH)
    ap.add_argument("--paper-state", default=paper.STATE_PATH)
    ap.add_argument("--paper-settings", default=paper.SETTINGS_PATH)
    a = ap.parse_args(argv)
    hl = MockHL() if a.mock else HL()
    now = dt.datetime.now(dt.timezone.utc)
    if a.mock:
        now = dt.datetime.fromtimestamp(hl.now_ms / 1000, dt.timezone.utc)
    try:
        with open(a.out) as f:
            prev_history = ((json.load(f).get("sentiment") or {}).get("history")) or []
    except (OSError, ValueError):
        prev_history = []
    res, markets = scan(hl, now, [] if a.mock else prev_history, None if a.mock else sentiment.fear_greed())
    if not a.mock and res["scanned"] == 0:
        sys.exit("No candles from Hyperliquid; keeping the last results.")
    reads.add(res, saved={} if a.mock else None, now=now)
    res = clean(res)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(res, f, separators=(",", ":"))
    n = sum(len(s["hits"]) for s in res["scans"].values())
    print(f"Wrote {a.out}: {res['scanned']} markets scanned, {n} setups, reads by {res['insights_by']}")
    st = paper.step(hl, res, markets, now, paper.load_settings(a.paper_settings), a.paper_state, checkin=a.checkin)
    print(f"Perps paper: {'on' if st['settings']['enabled'] else 'off'}, {len(st['positions'])} open, "
          f"{len(st['closed'])} closed, equity ${paper.equity(st):,.2f}")
    # a small paper summary inside perps.json, for the Home screen widget (perps_paper.json keeps growing)
    res["paper"] = TL.paper_summary(st, paper.equity(st), now)
    try:
        from .mood_report import what_if
        res["paper"]["what_if"] = what_if(st, res["paper"]["pl"])      # the widget's "What if" line
    except Exception as e:
        print(f"what-if failed: {type(e).__name__}: {e}")
    with open(a.out, "w") as f:
        json.dump(res, f, separators=(",", ":"))
    log_dir = os.path.join(os.path.dirname(a.paper_state) or ".", "logs")
    try:
        entered = {p["coin"] for p in st["positions"] if p["opened"] == now.isoformat()}
        logged = signals.log(res, markets, now, entered, log_dir)
        labeled = signals.label(hl, now, log_dir)
        print(f"Signal log: {len(logged)} new rows, {len(labeled)} labeled")
    except Exception as e:      # the research log must never stop a scan
        print(f"signal log failed: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
