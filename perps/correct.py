"""Correct the crypto paper account for the skipped-candle bug (fixed 2026-12-23 08:52 UTC).

Before the fix, the paper trader dropped the candle in progress at each check, so a stop, target or
liquidation touched between runs could go unseen. This re-walks each trade from its entry with candles
(1-minute where Hyperliquid still has them, else 5-minute) and applies the first level touched, as if the
bug had never existed:
  - closed trades from before the fix: the exit, reason, P&L and fees become the corrected ones
  - positions still open that were opened before the fix: closed at the level they touched, if any
  - cash moves by each trade's P&L difference; the equity curve moves by it from the corrected exit on
    (between a corrected exit and the old one the curve is approximate)
  - funding is kept up to the corrected exit time, in proportion to the time held
The originals are kept on each trade under "corrected". Every change goes to
docs/data/logs/perps_corrections.jsonl, the trade log gets a corrected row per trade (the latest row
for an id wins), and the Claude check-in and mood-exit logs get notes for the trades they covered.
It runs once: trades already corrected are skipped. Run it from the correct workflow (python -m perps.correct).
"""
import datetime as dt
import os
import sys

from scanner import tradelog as TL
from . import paper
from .hl import HL

FIX = dt.datetime(2026, 12, 23, 8, 52, 8, tzinfo=dt.timezone.utc)
STATE = paper.STATE_PATH
LOGS = os.path.join(os.path.dirname(STATE), "logs")
NOTE = ("Corrected for the skipped-candle bug fixed 2026-12-23 08:52 UTC: re-walked against "
        "{iv} candles from entry, as if the bug had never existed.")


def _ms(iso):
    return int(dt.datetime.fromisoformat(iso).timestamp() * 1000)


def _iso(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat()


def _bars(hl, coin, start, end):
    """1-minute candles when they reach back to the entry (Hyperliquid keeps about 3.5 days), else 5-minute."""
    for iv, step in (("1m", 60_000), ("5m", 300_000)):
        b = hl.candles(coin, iv, start - step, end)
        if b is not None and len(b) and int(b["t"].min()) <= start:
            return b[(b["t"] >= start - step) & (b["t"] <= end)], iv, step
    return None, None, None


def first_hit(p, hl, s, end_ms):
    """(price, reason, time ms, interval, step) of the first level touched from entry to end_ms, or None."""
    bars, iv, step = _bars(hl, p["coin"], p["opened_ms"], end_ms)
    if bars is None:
        return None, None
    q = {k: p[k] for k in ("side", "entry", "stop", "target", "liq", "stop_atr", "target_atr")}
    hit = paper._walk(q, bars, s.get("exit_slippage_bps", 0))
    if not hit:
        return None, iv
    price, reason, t = hit
    return (price, reason, max(t + step - 1, p["opened_ms"]), iv), iv


def _outcome(p, price, reason, t_ms, s, funding_full, held_end_ms):
    """P&L, fee and funding for an exit at price at t_ms. Funding scales with the time held."""
    span = max(1, held_end_ms - p["opened_ms"])
    held = min(1.0, max(0.0, (t_ms - p["opened_ms"]) / span))
    funding = funding_full * held
    fee = abs(price * p["size"]) * s["taker_fee_bps"] / 10_000
    pnl = paper.upnl(p, price) - fee - p["entry_fee"] - funding
    if reason == "liquidated":
        pnl = -(p["margin"] + p["entry_fee"] + funding)
    return round(pnl, 2), round(fee, 4), round(funding, 6)


def correct(st, hl, s, now):
    done_ids = {c["id"] for c in st.get("corrections", [])}
    rows, changes = [], []
    # 1. closed trades from before the fix
    for c in st["closed"]:
        if c.get("shadow") or c["id"] in done_ids or "corrected" in c or dt.datetime.fromisoformat(c["exit_time"]) >= FIX:
            continue
        end = _ms(c["exit_time"])
        hit, iv = first_hit(c, hl, s, end)
        if not hit:
            continue
        price, reason, t, iv = hit
        same_kind = reason.split()[0] == c["reason"].split()[0]
        pnl, fee, funding = _outcome(c, price, reason, min(t, end), s, c["funding_paid"], end)
        if same_kind and abs(pnl - c["pnl"]) < 0.5:
            continue                                      # the same exit, within 50 cents
        old = {k: c.get(k) for k in ("exit", "exit_time", "reason", "pnl", "pnl_pct", "exit_fee", "funding_paid")}
        c.update({"exit": price, "exit_time": _iso(min(t, end)), "reason": reason, "pnl": pnl,
                  "pnl_pct": round(pnl / c["margin"] * 100, 1), "exit_fee": fee, "funding_paid": funding,
                  "corrected": {**old, "note": NOTE.format(iv=iv), "at": now.isoformat()}})
        changes.append((c, old, iv))
    # 2. positions still open that were opened before the fix
    for p in list(st["positions"]):
        if dt.datetime.fromisoformat(p["opened"]) >= FIX or p["id"] in done_ids:
            continue
        now_ms = int(now.timestamp() * 1000)
        hit, iv = first_hit(p, hl, s, now_ms)
        if not hit:
            continue
        price, reason, t, iv = hit
        t = min(t, now_ms)
        pnl, fee, funding = _outcome(p, price, reason, t, s, p["funding_paid"], now_ms)
        refund = p["funding_paid"] - funding                     # funding charged after the corrected exit
        gross = paper.upnl(p, price)
        st["cash"] += refund + (0.0 if reason == "liquidated" else p["margin"] + gross - fee)
        st["positions"].remove(p)
        old = {"exit": None, "exit_time": None, "reason": "still open", "pnl": None}
        done = {**{k: v for k, v in p.items() if k not in ("mark", "mark_time")}, "exit": price, "exit_time": _iso(t),
                "reason": reason, "pnl": pnl, "pnl_pct": round(pnl / p["margin"] * 100, 1), "exit_fee": fee,
                "funding_paid": funding, "corrected": {**old, "note": NOTE.format(iv=iv), "at": now.isoformat()}}
        st["closed"].insert(0, done)
        changes.append((done, old, iv))
    if not changes:
        return []
    st["closed"].sort(key=lambda c: c["exit_time"], reverse=True)
    # 3. cash, the equity curve, events and logs
    for c, old, iv in changes:
        was_open = old["pnl"] is None
        delta = c["pnl"] - (old["pnl"] or 0.0)
        if not was_open:
            st["cash"] += delta
        t_new = dt.datetime.fromisoformat(c["exit_time"])
        if not was_open:
            for e in st.get("equity", []):
                if dt.datetime.fromisoformat(e["t"]) >= t_new:
                    e["equity"] = round(e["equity"] + delta, 2)
        sign = lambda v: f"{'+' if v >= 0 else '−'}${abs(v):,.2f}"
        text = (f"{c['label']}: was {old['reason']}" + (f", {sign(old['pnl'])}" if not was_open else "") +
                f"; corrected to {c['reason']} at {paper._px(c['exit'])}, {sign(c['pnl'])}")
        for e in st["events"]:
            if not was_open and e["text"].startswith(f"Closed {c['label']}") and e["t"][:16] == (old["exit_time"] or "")[:16]:
                e["text"] += f" [corrected: {c['reason']}, {sign(c['pnl'])}]"
        rows.append({"kind": "trade", "t": now.isoformat(), "id": c["id"], "label": c["label"], "candles": iv,
                     "old_reason": old["reason"], "old_exit_time": old["exit_time"], "old_pnl": old["pnl"],
                     "new_reason": c["reason"], "new_exit_time": c["exit_time"], "new_exit": c["exit"], "new_pnl": c["pnl"],
                     "delta": round(delta, 2) if not was_open else None, "text": text})
    total = round(sum(r["new_pnl"] - (r["old_pnl"] or 0) for r in rows if r["old_pnl"] is not None), 2)
    closed_now = [r for r in rows if r["old_pnl"] is None]
    summary = (f"Corrected {len(rows) - len(closed_now)} past trades for a bug that skipped price between checks "
               f"(fixed 2026-12-23 08:52 UTC): net {'+' if total >= 0 else '−'}${abs(total):,.2f}"
               + (f", and closed {len(closed_now)} open position{'s' if len(closed_now) != 1 else ''} at levels "
                  f"already touched" if closed_now else "") + ".")
    rows.append({"kind": "summary", "t": now.isoformat(), "trades": len(rows), "net_change": total, "text": summary})
    st.setdefault("corrections", []).extend({"id": r["id"], "t": now.isoformat()} for r in rows if r["kind"] == "trade")
    paper._event(st, now, summary)
    TL.append(os.path.join(LOGS, "perps_corrections.jsonl"), rows)
    TL.append(os.path.join(LOGS, "perps_trades.jsonl"),
              [{**paper.trade_row(c, c, s), "corrected": c["corrected"]} for c, _, _ in changes])
    claude = [c for c, old, _ in changes if str(old["reason"]).startswith("Claude")]
    if claude:
        TL.append(os.path.join(LOGS, "perps_checkins.jsonl"), [{
            "kind": "correction", "market": "perps", "t": now.isoformat(), "id": c["id"], "label": c["label"],
            "text": f"Superseded: under corrected prices this trade hit {c['reason']} at {c['exit_time'][:16]} UTC, "
                    f"before Claude's early exit, so the close and its claude_edge don't count."} for c in claude])
    moods = [c for c, _, _ in changes if c.get("mood_exits")]
    if moods:
        TL.append(os.path.join(LOGS, "perps_mood_exits.jsonl"), [{
            "kind": "result", "market": "perps", "t": now.isoformat(), "id": c["id"], "label": c["label"], "swing": int(w),
            "trigger_time": e["t"], "pnl_if_closed": e["pnl_if_closed"], "final_pnl": c["pnl"], "final_reason": c["reason"],
            "corrected": True, "void": e["t"] > c["exit_time"],
            "mood_edge": None if e["t"] > c["exit_time"] else round(e["pnl_if_closed"] - c["pnl"], 2)}
            for c in moods for w, e in sorted(c["mood_exits"].items(), key=lambda x: int(x[0]))])
    return rows


LIQ_CHECK = dt.datetime(2026, 12, 23, 13, 20, 22, tzinfo=dt.timezone.utc)
LIQ_NOTE = ("Re-run with the liquidation check added 2026-12-23 13:20 UTC: opened at {lev}x instead of {old}x, "
            "so the stop comes before liquidation.")


def liq_check(st, hl, s, now):
    """Apply the entry liquidation check to closed trades opened before it, as if it had always been there.
    The leverage is lowered (or the trade dropped) the way perps.paper.enter would have done it, and the
    trade is re-walked from entry to its exit with the new liquidation price."""
    done_ids = {c["id"] for c in st.get("liq_corrections", [])}
    rows = []
    for c in st["closed"]:
        if c.get("shadow") or c["id"] in done_ids or dt.datetime.fromisoformat(c["opened"]) >= LIQ_CHECK:
            continue
        e, d = c["entry"], 1 if c["side"] == "long" else -1
        mm = 1 / c["lev"] - abs(c["liq"] - e) / e
        lev = paper._safe_leverage(c["lev"], mm, abs(c["stop"] - e) / e, s.get("liq_buffer", 1.25))
        if lev == c["lev"]:
            continue
        orig = c.get("corrected") or {}
        old_exit_time, old_exit, old_reason = orig.get("exit_time") or c["exit_time"], orig.get("exit") or c["exit"], orig.get("reason") or c["reason"]
        before = {k: c.get(k) for k in ("lev", "size", "liq", "exit", "exit_time", "reason", "pnl", "pnl_pct", "entry_fee", "exit_fee", "funding_paid", "label")}
        if lev is None:                                   # it would have been skipped
            st["closed"].remove(c)
            delta, text = -c["pnl"], f"{c['label']}: would have been skipped by the liquidation check; removed ({-c['pnl']:+.2f})"
        else:
            ratio = lev / c["lev"]
            funding_full = (orig.get("funding_paid") if orig else c["funding_paid"]) * ratio
            q = {**c, "lev": lev, "size": c["size"] * ratio, "entry_fee": c["entry_fee"] * ratio, "liq": e * (1 - d * (1 / lev - mm))}
            end = _ms(old_exit_time)
            hit, iv = first_hit(q, hl, s, end)
            if hit and hit[1] != "liquidated":
                price, reason, t, _ = hit
            else:
                price, reason, t = old_exit, old_reason, end
            pnl, fee, funding = _outcome(q, price, reason, min(t, end), s, funding_full, end)
            delta = pnl - c["pnl"]
            c.update({"lev": lev, "size": q["size"], "entry_fee": round(q["entry_fee"], 4), "liq": q["liq"], "exit": price,
                      "exit_time": _iso(min(t, end)), "reason": reason, "pnl": pnl, "pnl_pct": round(pnl / c["margin"] * 100, 1),
                      "exit_fee": fee, "funding_paid": funding, "label": f"{c['coin']} {c['side']} {lev}x",
                      "lev_note": f"leverage lowered from {before['lev']}x to {lev}x so the stop comes before liquidation",
                      "liq_corrected": {**before, "note": LIQ_NOTE.format(lev=lev, old=before["lev"]), "at": now.isoformat()}})
            text = (f"{before['label']}: was {before['reason']}, {before['pnl']:+.2f}; with the liquidation check "
                    f"{c['label']}, {reason} at {paper._px(price)}, {pnl:+.2f}")
        st["cash"] += delta
        t_from = dt.datetime.fromisoformat(min(before["exit_time"], c["exit_time"]))
        for p in st.get("equity", []):
            if dt.datetime.fromisoformat(p["t"]) >= t_from:
                p["equity"] = round(p["equity"] + delta, 2)
        for ev in st["events"]:
            if ev["text"].startswith(f"Closed {before['label']}") or ev["text"].startswith(f"Opened {before['label']}"):
                ev["text"] += f" [liquidation check: {lev}x, {c['pnl']:+.2f}]" if lev else " [liquidation check: skipped]"
        rows.append({"kind": "liq_check", "t": now.isoformat(), "id": c["id"], "old": before, "new_lev": lev,
                     "new_reason": c["reason"] if lev else "skipped", "new_pnl": c["pnl"] if lev else 0.0,
                     "delta": round(delta, 2), "text": text})
    if not rows:
        return []
    total = round(sum(r["delta"] for r in rows), 2)
    summary = (f"Applied the new liquidation check to {len(rows)} earlier trade{'s' if len(rows) != 1 else ''}, "
               f"as if it had always been there: net {'+' if total >= 0 else '−'}${abs(total):,.2f}.")
    rows.append({"kind": "summary", "t": now.isoformat(), "net_change": total, "text": summary})
    st.setdefault("liq_corrections", []).extend({"id": r["id"], "t": now.isoformat()} for r in rows if r["kind"] == "liq_check")
    paper._event(st, now, summary)
    TL.append(os.path.join(LOGS, "perps_corrections.jsonl"), rows)
    TL.append(os.path.join(LOGS, "perps_trades.jsonl"),
              [{**paper.trade_row(c, c, s), "corrected": c.get("corrected"), "liq_corrected": c.get("liq_corrected")}
               for c in st["closed"] if c["id"] in {r["id"] for r in rows if r.get("new_lev")}])
    return rows


def main():
    s = paper.load_settings()
    st = paper.load_state(s, STATE)
    now = dt.datetime.now(dt.timezone.utc)
    hl = HL()
    rows = correct(st, hl, s, now) + liq_check(st, hl, s, now)
    if not rows:
        print("Nothing to correct.")
        return 0
    paper._write(st, STATE)
    for r in rows:
        print(r["text"])
    print(f"cash ${st['cash']:,.2f}, equity ${paper.equity(st):,.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
