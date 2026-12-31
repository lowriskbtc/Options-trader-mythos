"""Crypto paper trades with the market mood vs against it, from the corrected record.

A trade is "with" the mood when the mood at entry was +10 or higher for a long, or -10 or lower for a short;
"against" is the reverse; anything between is "neutral". The pattern was spotted on 2026-12-28, so trades opened
after that ("fresh") are the fair test. Prints a short report; changes nothing.

    python -m perps.mood_report            (reads docs/data/perps_paper.json)
"""
import datetime as dt
import json
import random
import statistics as st
import sys

PATH = "docs/data/perps_paper.json"
SPOTTED = "2026-12-28T13:45:00+00:00"       # when the with/against pattern was first pointed out
FILTER_ON = "2026-12-31T16:00:00+00:00"     # from here the trader skips against-mood trades and follows them on paper


def tag(c):
    m = (c.get("at_entry") or {}).get("mood")
    if m is None:
        return None
    s = m if c["side"] == "long" else -m
    return "with" if s >= 10 else "against" if s <= -10 else "neutral"


def what_if(state, pl):
    """For the widget: the account P&L without the trades taken against the mood, and the filter's own record
    (skipped trades followed on paper since it went on)."""
    closed = [c for c in state.get("closed", []) if not c.get("shadow")]
    against = [c for c in closed if tag(c) == "against"]
    skipped = state.get("mood_skips_closed", [])
    return {"pl_without_against": round(pl - sum(c["pnl"] for c in against), 2), "against_trades": len(against),
            "against_pnl": round(sum(c["pnl"] for c in against), 2), "filter_since": FILTER_ON,
            "skipped_closed": len(skipped), "skipped_pnl": round(sum(c["pnl"] for c in skipped), 2),
            "skipped_open": len(state.get("mood_skips", []))}


def luck(pnls, n_boot=20000, seed=7):
    """Share of bootstrap resamples whose average is on the other side of zero."""
    if len(pnls) < 3:
        return None
    rnd = random.Random(seed)
    means = [st.mean(rnd.choices(pnls, k=len(pnls))) for _ in range(n_boot)]
    m = st.mean(pnls)
    return sum((x <= 0) if m > 0 else (x >= 0) for x in means) / n_boot


def line(name, rows):
    p = [c["pnl"] for c in rows]
    if not p:
        return f"{name}: no trades"
    w = sum(x > 0 for x in p)
    l = luck(p)
    odds = "" if l is None else f", {l:.0%} chance it's luck"
    return f"{name}: {len(p)} trades, {w} wins ({w / len(p):.0%}), {sum(p):+,.0f} net, {st.mean(p):+.1f} a trade{odds}"


def report(state, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    closed = [c for c in state["closed"] if not c.get("shadow")]
    out = [f"Crypto mood report, {now:%b %d %H:%M} UTC"]
    for title, rows in (("All trades", closed),
                        ("Fresh trades (opened after the pattern was spotted on Dec 28)",
                         [c for c in closed if c["opened"] >= SPOTTED])):
        out.append(f"\n{title}")
        out.append("  " + line("Everything", rows))
        for t in ("with", "against", "neutral"):
            out.append("  " + line(t.capitalize(), [c for c in rows if tag(c) == t]))
        w = sum(c["pnl"] for c in rows if tag(c) != "against")
        out.append(f"  Without the against-mood trades: {w:+,.0f} instead of {sum(c['pnl'] for c in rows):+,.0f}")
    real = [c for c in closed if c["opened"] >= FILTER_ON]
    skipped = [c for c in state.get("mood_skips_closed", []) if c["opened"] >= FILTER_ON]
    out.append("\nSince the mood filter went on (Dec 31): real trades vs the skipped against-mood trades")
    out.append("  " + line("Taken", real))
    out.append("  " + line("Skipped, followed on paper", skipped))
    out.append(f"  Still being followed: {len(state.get('mood_skips', []))} skipped, {len(state.get('positions', []))} real open")
    if skipped:
        out.append(f"  The filter so far: {'saved' if sum(c['pnl'] for c in skipped) < 0 else 'cost'} "
                   f"${abs(sum(c['pnl'] for c in skipped)):,.0f}")
    since = (now - dt.timedelta(days=1)).isoformat()
    day = [c for c in closed if c["exit_time"] >= since]
    day_skips = [c for c in state.get("mood_skips_closed", []) if c["exit_time"] >= since]
    out.append("\nLast 24 hours")
    for t in ("with", "against", "neutral"):
        r = [c for c in day if tag(c) == t]
        if r:
            out.append(f"  {t.capitalize()}: {len(r)} closed, {sum(c['pnl'] for c in r):+,.0f}")
    if day_skips:
        out.append(f"  Skipped against-mood (paper only): {len(day_skips)} closed, {sum(c['pnl'] for c in day_skips):+,.0f}")
    if not day and not day_skips:
        out.append("  No trades closed")
    return "\n".join(out)


def main():
    with open(PATH) as f:
        print(report(json.load(f)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
