"""Run the scans and write docs/data/results.json.

    python -m scanner.run                    # mode from the clock (manual run)
    python -m scanner.run --scheduled        # cron: skip outside windows / repeats
    python -m scanner.run --mode close|premarket|open
    python -m scanner.run --mock --mode open # sample data, no network
"""
import argparse
import datetime as dt
import json
import math
import os
import sys
from zoneinfo import ZoneInfo

from . import config as C
from . import contracts as K
from . import sentiment
from . import signals
from . import tradelog
from . import paper
from . import insights
from . import watch as W
from .indicators import snapshot
from .setups import SCANS

ET = ZoneInfo("America/New_York")

QUOTE_NOTES = {
    "close": "Quotes at the close — rechecked at 10 AM",
    "premarket": "Options aren't trading yet — prior-session quotes, rechecked at 10 AM",
    "open": "Live quotes (Yahoo, ~15 min delayed)",
    "monitor": "Option quotes from the after-open check; prices and status are current",
}


def clean(o):
    """Make the payload JSON-safe (NaN -> None, dates -> iso)."""
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else round(o, 4)
    if isinstance(o, (dt.date, dt.datetime)):
        return o.isoformat()
    return o


def criteria_text():
    b, i = C.BASE, C.INDICATORS
    return {
        "base": [f"Price > ${b['min_price']:.0f}",
                 f"{b['avg_volume_days']}-day avg volume > {b['min_avg_volume'] / 1e6:g}M",
                 "Lists weekly options",
                 "Judged on finished daily candles only"],
        "breakout": [f"Above {i['sma_slow']}-day MA",
                     f"0–{C.BREAKOUT['max_dist_pct']:g}% below prior {i['level_lookback']}-day high",
                     f"Bollinger width in lowest {C.BREAKOUT['bb_rank_max']}% of ~6 months",
                     "5-day avg volume above 20-day avg",
                     f"RSI {C.BREAKOUT['rsi_min']}–{C.BREAKOUT['rsi_max']}"],
        "pullback": [f"Above {i['sma_slow']}-day MA",
                     f"Close within ±{C.PULLBACK['sma20_band_pct']:g}% of {i['sma_fast']}-day MA",
                     f"RSI {C.PULLBACK['rsi_min']}–{C.PULLBACK['rsi_max']}",
                     "5-day avg volume below 20-day avg"],
        "breakdown": [f"Below {i['sma_slow']}-day MA",
                      f"0–{C.BREAKDOWN['max_dist_pct']:g}% above prior {i['level_lookback']}-day low",
                      f"Bollinger width in lowest {C.BREAKDOWN['bb_rank_max']}% of ~6 months",
                      "5-day avg volume above 20-day avg",
                      f"RSI {C.BREAKDOWN['rsi_min']}–{C.BREAKDOWN['rsi_max']}"],
        "status": ["Ready — setup intact, level not hit yet",
                   f"Triggered — through the level by up to {C.WATCH['max_chase_pct']:g}%",
                   f"Gapped past — more than {C.WATCH['max_chase_pct']:g}% through (chasing)",
                   "Invalid — lost the 50-day MA (or the 20-day MA for pullbacks)"],
        "contracts": [f"{C.CONTRACTS['dte_min']}–{C.CONTRACTS['dte_max']} DTE",
                      f"ATM to {C.CONTRACTS['strikes_out']} strike OTM (at current price)",
                      f"Open interest > {C.CONTRACTS['min_open_interest']}",
                      f"Spread < {C.CONTRACTS['max_spread_pct']:g}% of mid",
                      "Flags earnings before expiration"],
        "schedule": ["~4:15 PM: setups on finished candles → next day's watchlist",
                     "~9:00 AM: pre-market gap check",
                     "~10:00 AM: status at current price + live option quotes"],
    }


HISTORY_DAYS = 40


def history(df) -> dict:
    """Last ~2 months of finished candles for charts: dates, closes, 20/50-day MAs, volume."""
    i = C.INDICATORS
    close = df["Close"]
    s20 = close.rolling(i["sma_fast"], min_periods=i["sma_fast"]).mean()
    s50 = close.rolling(i["sma_slow"], min_periods=i["sma_slow"]).mean()
    tail = slice(-HISTORY_DAYS, None)
    r2 = lambda s: [None if v != v else round(float(v), 2) for v in s.iloc[tail]]
    return {
        "dates": [str(d.date()) for d in df.index[tail]],
        "close": r2(close), "sma20": r2(s20), "sma50": r2(s50),
        "volume": [int(v) if v == v else 0 for v in df["Volume"].iloc[tail]],
    }


def finished_bars(bars: dict, today: dt.date, mode: str) -> dict:
    """Drop today's still-forming candle except after the close."""
    if mode == "close":
        return bars
    return {s: df[df.index.date < today] for s, df in bars.items()}


def run(provider, symbols, mode, now=None, prev=None):
    now = now or dt.datetime.now(ET)
    today = now.date()
    errors = []

    print(f"[{mode}] downloading daily bars for {len(symbols)} symbols…")
    bars = finished_bars(provider.bars(symbols), today, mode)
    bars = {s: df for s, df in bars.items() if len(df)}
    print(f"  got {len(bars)}")
    missing = sorted(set(symbols) - set(bars))
    notes = []
    if len(missing) > 5:      # a real outage: show it as an error
        errors.append(f"No price data: {', '.join(missing[:30])}{'…' if len(missing) > 30 else ''}")
    elif missing:             # Yahoo drops the odd ticker now and then; the next run tries again
        notes.append(f"Yahoo returned no data for {', '.join(missing)} in this scan; the next full scan tries again.")
    session = max((df.index[-1].date() for df in bars.values()), default=None)

    # 1) setups on finished candles
    hits = {k: [] for k in SCANS}
    for sym, df in bars.items():
        if df.index[-1].date() != session:
            continue  # stale ticker (halted / delisted)
        m = snapshot(df, C.INDICATORS)
        if not m:
            continue
        for key, spec in SCANS.items():
            ok, checks = spec["fn"](m)
            if ok:
                hits[key].append({"ticker": sym, "metrics": m, "history": history(df),
                                  "checks": [{"label": l, "ok": bool(v)} for l, v in checks]})

    # 2) current price + status (pre-market / open)
    all_syms = sorted({h["ticker"] for v in hits.values() for h in v})
    mood_syms = [s for s, _ in sentiment.INDEXES] + [sentiment.VIX]
    live = provider.live_prices(all_syms + mood_syms) if mode != "close" else {}
    try:                      # the market mood is logged with every setup; it must never stop a scan
        mood = sentiment.full(provider, bars, now, live, (prev or {}).get("sentiment"), closed=mode == "close")
    except Exception as e:
        print(f"market mood failed: {type(e).__name__}: {e}")
        mood = (prev or {}).get("sentiment")

    # 3) weekly check, earnings, contracts
    cache, out_scans = {}, {}
    for key, spec in SCANS.items():
        side, kept = spec["side"], []
        for h in hits[key]:
            sym, m = h["ticker"], h["metrics"]
            if sym not in cache:
                exps = provider.expirations(sym)
                cache[sym] = {"exps": exps, "earn": provider.next_earnings(sym, today) if exps else None}
            exps, earn = cache[sym]["exps"], cache[sym]["earn"]
            if not exps or not K.has_weeklies(exps, today):
                continue  # base filter: weekly options

            px, px_time = live.get(sym, (m["price"], None))
            h["live"] = {"price": px, "time": px_time,
                         "gap_pct": (px / m["price"] - 1) * 100 if px_time else None}
            h["status"], h["status_note"] = W.status(key, m, px)

            rows = []
            for expiry, dte in K.target_expirations(exps, today):
                calls, puts = provider.chain(sym, expiry)
                df = calls if side == "call" else puts
                if df is None or df.empty:
                    continue
                strikes = K.pick_strikes(df["strike"].tolist(), px, side)
                rows += K.evaluate(df, strikes, side, expiry, dte, earn, dt.date.fromisoformat(expiry))
            h["earnings_date"] = earn
            h["earnings_before_exp"] = any(r["earnings_before_exp"] for r in rows) or bool(
                earn and earn <= today + dt.timedelta(days=C.CONTRACTS["dte_max"]))
            h["contracts"] = rows
            h["liquid_contracts"] = sum(r["passes"] for r in rows)
            kept.append(h)
        kept.sort(key=lambda h: (W.ORDER[h["status"]], -h["liquid_contracts"], h["ticker"]))
        out_scans[key] = {"label": spec["label"], "side": side, "hits": kept}
        print(f"  {spec['label']}: {len(kept)} hits")

    runs = dict((prev or {}).get("runs") or {})
    runs[mode] = now.isoformat()
    return {
        "generated_at": now.isoformat(),
        "mode": mode,
        "runs": runs,
        "session_date": session,
        "trade_date": W.next_weekday(today) if mode == "close" else today,
        "quotes_note": QUOTE_NOTES[mode],
        "data_source": provider.name,
        "sample": provider.__class__.__name__ == "MockProvider",
        "universe_size": len(symbols),
        "scanned": len(bars),
        "criteria": criteria_text(),
        "rsi_bands": {k: [getattr(C, k.upper())["rsi_min"], getattr(C, k.upper())["rsi_max"]] for k in SCANS},
        "chase_pct": C.WATCH["max_chase_pct"],
        "pullback_band_pct": C.PULLBACK["sma20_band_pct"],
        "scans": out_scans,
        "sentiment": mood,
        "errors": errors, "notes": notes,
    }


def market_open(now):
    """Regular session, with 5 minutes for option quotes to settle after the open."""
    t = now.astimezone(ET).time()
    return now.astimezone(ET).weekday() < 5 and dt.time(9, 35) <= t < dt.time(16, 0)


def refresh_contracts(provider, h, side, today):
    """Re-pull the option quotes for a hit's expiries around the live price. Keeps the old rows on any error."""
    try:
        px = (h.get("live") or {}).get("price") or h["metrics"]["price"]
        earn = dt.date.fromisoformat(h["earnings_date"]) if h.get("earnings_date") else None
        rows = []
        for expiry in sorted({c["expiry"] for c in h.get("contracts", [])}):
            calls, puts = provider.chain(h["ticker"], expiry)
            df = calls if side == "call" else puts
            if df is None or df.empty:
                continue
            exp = dt.date.fromisoformat(expiry)
            rows += K.evaluate(df, K.pick_strikes(df["strike"].tolist(), px, side), side, expiry, (exp - today).days, earn, exp)
        quoted = [r for r in rows if r.get("spread_pct") is not None]
        if quoted:            # blank quotes (pre-market, halted) never replace real ones
            h["contracts"], h["liquid_contracts"] = rows, sum(r["passes"] for r in rows)
            h["contracts_time"] = dt.datetime.now(ET).isoformat()
    except Exception as e:
        print(f"contract refresh failed for {h.get('ticker')}: {type(e).__name__}")


def monitor(provider, prev, now):
    """Price check between full scans (every 15 minutes in market hours): current price and status for each hit, nothing re-scanned."""
    res = json.loads(json.dumps(prev))
    same_day = res.get("trade_date") == now.date().isoformat()
    syms = sorted({h["ticker"] for s in res["scans"].values() for h in s["hits"]})
    live = provider.live_prices(syms + [s for s, _ in sentiment.INDEXES] + [sentiment.VIX])
    try:
        res["sentiment"] = sentiment.refresh(res.get("sentiment"), live, now)
    except Exception as e:
        print(f"market mood refresh failed: {type(e).__name__}: {e}")
    for key, scan in res["scans"].items():
        for h in scan["hits"]:
            if same_day and h.get("status") == "invalid":
                continue   # a setup that broke today stays dropped; the next full scan rebuilds the list
            if h["ticker"] in live:
                px, t = live[h["ticker"]]
                h["live"] = {"price": round(px, 4), "time": t, "gap_pct": round((px / h["metrics"]["price"] - 1) * 100, 4)}
                h["status"], h["status_note"] = W.status(key, h["metrics"], px)
                if h["status"] == "invalid":
                    h["dropped_at"] = now.isoformat()
                elif h.get("contracts") and market_open(now):
                    refresh_contracts(provider, h, scan.get("side"), now.date())
        scan["hits"].sort(key=lambda h: (W.ORDER.get(h.get("status"), 0), -h.get("liquid_contracts", 0), h["ticker"]))
    res["mode"], res["generated_at"] = "monitor", now.isoformat()
    res["runs"] = {**(res.get("runs") or {}), "monitor": now.isoformat()}
    res["trade_date"], res["quotes_note"] = now.date().isoformat(), QUOTE_NOTES["monitor"]
    return res


def load_prev(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["auto", "close", "premarket", "open", "monitor"], default="auto")
    ap.add_argument("--scheduled", action="store_true",
                    help="cron run: skip outside time windows and repeat runs of the same mode today")
    ap.add_argument("--checkin", action="store_true", help="Claude reviews open paper positions now (a price check run)")
    ap.add_argument("--mock", action="store_true", help="use sample data, no network")
    ap.add_argument("--out", default=C.OUTPUT_PATH)
    ap.add_argument("--paper-state", default=paper.STATE_PATH)
    ap.add_argument("--paper-settings", default=paper.SETTINGS_PATH)
    a = ap.parse_args(argv)

    now = dt.datetime.now(ET)
    prev = load_prev(a.out)
    if prev and prev.get("sample"):
        prev = None

    mode = "monitor" if a.checkin else a.mode
    if mode == "auto":
        mode = W.resolve_mode(now)
        if mode is None:
            if a.scheduled:
                print(f"{now:%a %H:%M} ET is outside every run window — skipping.")
                return
            mode = "close"  # manual run off-hours: use finished candles

    ran_today = lambda m: bool(prev) and (lambda r: bool(r) and dt.datetime.fromisoformat(r).astimezone(ET).date() == now.date())((prev.get("runs") or {}).get(m))
    if a.scheduled and mode == "open" and ran_today("open"):
        mode = "monitor"   # later runs in market hours check prices and paper positions
    elif a.scheduled and mode != "monitor" and ran_today(mode):
        print(f"{mode} already ran today — skipping.")
        return
    if mode == "monitor" and not prev:
        mode = "open"      # nothing to monitor yet: do the full scan

    if a.mock:
        from .data import MockProvider
        p = MockProvider()
        symbols = p.symbols
    else:
        from .data import YahooProvider
        p = YahooProvider()
        symbols = list(dict.fromkeys(C.UNIVERSE))

    if mode == "monitor":
        result = clean(monitor(p, prev, now))
    else:
        result = clean(run(p, symbols, mode, now=now, prev=prev))
        if not a.mock and result["scanned"] == 0:
            sys.exit("No price data downloaded — Yahoo may be rate-limiting; keeping last results.")
    insights.add(result, saved={} if a.mock else None, now=now)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(result, f, separators=(",", ":"))
    print(f"Wrote {a.out} (reads by {result.get('insights_by')})")

    if mode != "premarket":
        st = paper.step(p, result, mode, now, paper.load_settings(a.paper_settings), a.paper_state, checkin=a.checkin)
        result["paper"] = tradelog.paper_summary(st, paper.equity(st), now)   # for the Home screen widget
        with open(a.out, "w") as f:
            json.dump(result, f, separators=(",", ":"))
        print(f"Paper: {'on' if st['settings']['enabled'] else 'off'}, {len(st['positions'])} open, "
              f"{len(st['closed'])} closed, equity ${paper.equity(st):,.2f}")
        bought = {x["ticker"] for x in st["positions"] if x["entry_time"] == now.isoformat()}
    else:
        bought = set()
    log_dir = os.path.join(os.path.dirname(a.paper_state) or ".", "logs")
    try:                      # research log; must never stop a scan
        logged = signals.log(result, mode, now, bought, log_dir)
        labeled = signals.label(p, now, log_dir) if mode == "close" else []
        print(f"Signal log: {len(logged)} new rows, {len(labeled)} labeled")
    except Exception as e:
        print(f"signal log failed: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
