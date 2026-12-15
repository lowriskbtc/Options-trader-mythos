"""Run all three scans and write docs/data/results.json.

    python -m scanner.run           # real data (Yahoo)
    python -m scanner.run --mock    # sample data, no network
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
from .indicators import snapshot
from .setups import SCANS

ET = ZoneInfo("America/New_York")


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
                 "Lists weekly options"],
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
        "contracts": [f"{C.CONTRACTS['dte_min']}–{C.CONTRACTS['dte_max']} DTE",
                      f"ATM to {C.CONTRACTS['strikes_out']} strike OTM",
                      f"Open interest > {C.CONTRACTS['min_open_interest']}",
                      f"Spread < {C.CONTRACTS['max_spread_pct']:g}% of mid",
                      "Flags earnings before expiration"],
    }


def run(provider, symbols, now=None):
    now = now or dt.datetime.now(ET)
    today = now.date()
    errors = []

    print(f"Downloading daily bars for {len(symbols)} symbols…")
    bars = provider.bars(symbols)
    print(f"  got {len(bars)}")
    missing = sorted(set(symbols) - set(bars))
    if missing:
        errors.append(f"No price data: {', '.join(missing[:30])}{'…' if len(missing) > 30 else ''}")

    # 1) technical screen
    hits = {k: [] for k in SCANS}
    for sym, df in bars.items():
        m = snapshot(df, C.INDICATORS)
        if not m:
            continue
        for key, spec in SCANS.items():
            ok, checks = spec["fn"](m)
            if ok:
                hits[key].append({"ticker": sym, "metrics": m,
                                  "checks": [{"label": l, "ok": bool(v)} for l, v in checks]})

    # 2) options: weekly check, contracts, earnings (only for hits)
    cache = {}
    out_scans = {}
    for key, spec in SCANS.items():
        side = spec["side"]
        kept = []
        for h in hits[key]:
            sym = h["ticker"]
            if sym not in cache:
                exps = provider.expirations(sym)
                cache[sym] = {"exps": exps, "earn": provider.next_earnings(sym, today) if exps else None}
            exps, earn = cache[sym]["exps"], cache[sym]["earn"]
            if not exps or not K.has_weeklies(exps, today):
                continue  # base filter: weekly options
            rows = []
            for expiry, dte in K.target_expirations(exps, today):
                calls, puts = provider.chain(sym, expiry)
                df = calls if side == "call" else puts
                if df is None or df.empty:
                    continue
                strikes = K.pick_strikes(df["strike"].tolist(), h["metrics"]["price"], side)
                rows += K.evaluate(df, strikes, side, expiry, dte, earn, dt.date.fromisoformat(expiry))
            h["earnings_date"] = earn
            h["earnings_before_exp"] = any(r["earnings_before_exp"] for r in rows) or bool(
                earn and earn <= today + dt.timedelta(days=C.CONTRACTS["dte_max"]))
            h["contracts"] = rows
            h["liquid_contracts"] = sum(r["passes"] for r in rows)
            kept.append(h)
        # liquid names first, then the tightest setup
        kept.sort(key=lambda h: (-h["liquid_contracts"], h["ticker"]))
        out_scans[key] = {"label": spec["label"], "side": side, "hits": kept}
        print(f"{spec['label']}: {len(kept)} hits")

    return {
        "generated_at": now.isoformat(),
        "data_source": provider.name,
        "sample": provider.__class__.__name__ == "MockProvider",
        "universe_size": len(symbols),
        "scanned": len(bars),
        "criteria": criteria_text(),
        "scans": out_scans,
        "errors": errors,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="use sample data, no network")
    ap.add_argument("--out", default=C.OUTPUT_PATH)
    a = ap.parse_args(argv)

    if a.mock:
        from .data import MockProvider
        p = MockProvider()
        symbols = p.symbols
    else:
        from .data import YahooProvider
        p = YahooProvider()
        symbols = list(dict.fromkeys(C.UNIVERSE))

    result = clean(run(p, symbols))
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(result, f, indent=1)
    print(f"Wrote {a.out}")
    if not a.mock and result["scanned"] == 0:
        sys.exit("No price data downloaded — Yahoo may be rate-limiting; keeping run as failed.")


if __name__ == "__main__":
    main()
