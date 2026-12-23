"""Re-check every closed crypto paper trade against 5-minute candles.

Until 2026-12-23 the paper trader walked 15-minute candles but dropped the one in progress at each check,
so most of every quarter hour went unseen: a stop, target or liquidation touched mid-candle could be missed.
This walks each trade's 5-minute candles from entry to its real exit. If a level was touched first, that is
the corrected exit. Otherwise the real exit stands. Fees and funding follow the paper trader's own math.
Funding is scaled to the corrected holding time.

The report goes to docs/data/logs/perps_rewalk.json. It changes no trade or state.
Run it from the rewalk workflow (python -m perps.rewalk).
"""
import datetime as dt
import json
import os
import sys

from scanner import tradelog as TL
from . import paper
from .hl import HL

LOG = "docs/data/logs/perps_trades.jsonl"
OUT = "docs/data/logs/perps_rewalk.json"


def _ms(iso):
    return int(dt.datetime.fromisoformat(iso).timestamp() * 1000)


def rewalk(row, hl, s):
    p = {"side": row["side"], "entry": row["entry"], "stop": row["stop"], "target": row["target"], "liq": row["liq"],
         "stop_atr": row["stop_atr"], "target_atr": row["target_atr"], "size": row["size"]}
    start, end = _ms(row["opened"]), _ms(row["closed"])
    bars = hl.candles(row["coin"], "5m", start - 300_000, end)
    out = {"id": row["id"], "coin": row["coin"], "side": row["side"], "opened": row["opened"], "closed": row["closed"],
           "reason": row["reason"], "pnl": row["net_pnl"]}
    if bars is None or not len(bars):
        return {**out, "checked": False, "new_reason": row["reason"], "new_pnl": row["net_pnl"], "changed": False}
    bars = bars[(bars["t"] >= start - 300_000) & (bars["t"] <= end)]
    hit = paper._walk(p, bars, s.get("exit_slippage_bps", 0))
    if not hit or (hit[2] and hit[2] + 300_000 > end and hit[1].split()[0] == row["reason"].split()[0]):
        return {**out, "checked": True, "new_reason": row["reason"], "new_pnl": row["net_pnl"], "changed": False}
    price, reason, t = hit
    held = max(0.0, (min(t + 300_000, end) - start) / (end - start)) if end > start else 1.0
    fee = abs(price * row["size"]) * s["taker_fee_bps"] / 10_000
    d = 1 if row["side"] == "long" else -1
    gross = (price - row["entry"]) * d * row["size"]
    funding = (row.get("funding") or 0.0) * held
    pnl = gross - fee - row["entry_fee"] - funding
    if reason == "liquidated":
        pnl = -(row["margin"] + row["entry_fee"] + funding)
    when = dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).isoformat() if t else None
    return {**out, "checked": True, "new_reason": reason, "new_time": when, "new_pnl": TL.rnd(pnl, 2),
            "changed": reason.split()[0] != row["reason"].split()[0] or abs(pnl - row["net_pnl"]) > 0.5}


def main():
    s = paper.load_settings()
    rows = {}
    for r in TL.read(LOG):
        rows[r["id"]] = r                       # one row per trade, the latest
    hl = HL()
    res = [rewalk(r, hl, s) for r in sorted(rows.values(), key=lambda r: r["opened"])]
    old, new = sum(r["pnl"] for r in res), sum(r["new_pnl"] for r in res)
    report = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(), "trades": len(res),
              "checked": sum(r["checked"] for r in res), "changed": sum(r["changed"] for r in res),
              "net_pnl_logged": TL.rnd(old, 2), "net_pnl_corrected": TL.rnd(new, 2),
              "wins_logged": sum(r["pnl"] > 0 for r in res), "wins_corrected": sum(r["new_pnl"] > 0 for r in res),
              "rows": res}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(report, f, indent=1)
    print(f"{len(res)} trades, {report['checked']} checked, {report['changed']} changed: "
          f"net ${old:,.2f} logged, ${new:,.2f} corrected")
    for r in res:
        if r["changed"]:
            print(f"  {r['coin']} {r['side']} {r['opened'][:16]}: {r['reason']} {r['pnl']:+.2f} -> {r['new_reason']} {r['new_pnl']:+.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
