"""Claude check-in: Claude reviews every open PAPER position and decides hold or close early.

When it runs
  - on request: the "claude-checkin" workflow (the dashboard's "Ask Claude to check positions")
  - on its own, only while positions are open: options at the times in settings
    (default 11:30 AM and 3:15 PM ET), perps every few hours (default 4). One API call per check-in.

What it does
  - sends Claude the current numbers for each position (P&L, best/worst so far, distance to the
    stop and target, time left, whether the setup still holds, funding, market mood)
  - Claude answers hold or close, with a confidence and a reason. The rules (stop, target, time,
    setup-invalid exit) keep running either way.
  - "close" with confidence at or above min_confidence closes the paper position at the price a real
    exit would get (options: the bid, during market hours only; perps: the impact price)
  - every decision goes to docs/data/logs/<market>_checkins.jsonl, and the latest one is shown on the
    position on the dashboard

Was it worth it? Each position Claude closes keeps running as a "shadow" under the normal rules.
When the shadow exits, a row with kind "shadow_outcome" records the P&L of selling early versus
holding ("claude_edge" = early exit P&L minus what holding would have made).

Paper trading only: nothing is ever sent to a broker.
"""
import datetime as dt
import json
import os
import urllib.request

from . import tradelog as TL

MODEL = os.environ.get("CHECKIN_MODEL", "claude-sonnet-5-5")
API_URL = "https://api.anthropic.com/v1/messages"
DEFAULTS = {"auto": True, "act": True, "min_confidence": 0.7, "times": ["11:30", "15:15"], "every_hours": 4}

SYSTEM = (
    "You are the risk manager for a PAPER trading account (a simulation; nothing is sent to a broker). "
    "Each item is an open position with the numbers available right now. For each one decide \"hold\" "
    "(let the system's own rules handle it: its stop, its target, its time limit and its exit when the setup "
    "breaks) or \"close\" (exit now, at the price shown as exit_now).\n"
    "Close early only when the numbers say the trade's reason is gone or the remaining upside no longer "
    "justifies the risk. Examples: the move the setup bet on has mostly played out and momentum is fading "
    "short of the target; the setup is close to failing (price back at the level, RSI rolling over, volume "
    "drying up); for options, time decay will eat most of what is left before the expected move (few days "
    "to expiry, stock not moving); for perps, funding is piling up or the market mood has turned against "
    "the position; a good unrealized gain is at real risk of turning into a loss. Do not close a position "
    "just because it is down: the stop exists for that.\n"
    "Default to hold when unsure. Closing early has a cost: the spread and fees, and giving up the target.\n"
    "Return only JSON, one entry for every id: "
    "{\"<id>\": {\"action\": \"hold\" or \"close\", \"confidence\": 0.0 to 1.0, "
    "\"reason\": \"one or two plain sentences that cite the numbers\"}}. "
    "Judge this simulation only; do not give advice about real trades."
)


def settings_of(settings):
    return {**DEFAULTS, **(settings.get("claude_checkin") or {})}


def ask(items, key=None, timeout=60):
    """{id: {"action", "confidence", "reason"}} from Claude, or {} without a key."""
    key = key or os.environ.get("ANTHROPIC_API_KEY")
    if not key or not items:
        return {}
    body = json.dumps({"model": MODEL, "max_tokens": 2000, "system": SYSTEM,
                       "messages": [{"role": "user", "content": json.dumps(items, default=str)}]}).encode()
    req = urllib.request.Request(API_URL, data=body, method="POST", headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    text = text[text.find("{"): text.rfind("}") + 1]
    out = {}
    for k, v in json.loads(text).items():
        if isinstance(v, dict) and v.get("action") in ("hold", "close"):
            try:
                conf = max(0.0, min(1.0, float(v.get("confidence", 0))))
            except (TypeError, ValueError):
                conf = 0.0
            out[str(k)] = {"action": v["action"], "confidence": conf, "reason": str(v.get("reason", "")).strip()[:400]}
    return out


def due(state, cs, now, market, force=False, can_act=True):
    """Whether a check-in should run now."""
    if not state.get("positions"):
        return False
    if force:
        return True
    if not cs["auto"] or not can_act:
        return False
    last = (state.get("checkin") or {}).get("last")
    last = dt.datetime.fromisoformat(last) if last else None
    if market == "perps":
        return last is None or (now - last).total_seconds() >= cs["every_hours"] * 3600
    for hhmm in cs["times"]:
        h, m = (int(x) for x in hhmm.split(":"))
        slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if now >= slot and (last is None or last < slot):
            return True
    return False


def apply(state, decisions, facts, cs, now, market, close_fn, can_act, log_dir):
    """Store each decision on its position, close the confident "close" calls, log everything.
    close_fn(p, reason) closes p at the current exit price and returns the closed trade dict."""
    rows = []
    for p in list(state["positions"]):
        d = decisions.get(str(p["id"]))
        if not d:
            continue
        f = facts.get(str(p["id"])) or {}
        acted = d["action"] == "close" and d["confidence"] >= cs["min_confidence"] and cs["act"] and can_act
        p["claude"] = {"t": now.isoformat(), **d, "acted": acted}
        row = {"kind": "decision", "t": now.isoformat(), "market": market, "id": p["id"], "label": p.get("label"),
               "model": MODEL, **d, "acted": acted, "can_act": can_act, "min_confidence": cs["min_confidence"], "facts": f}
        if acted:
            done = close_fn(p, f"Claude check-in: {d['reason']}")
            if done:
                done["claude"] = p["claude"]
                row["exit_price"], row["early_pnl"] = done.get("exit_price", done.get("exit")), done.get("pnl")
                shadow = json.loads(json.dumps(p))
                shadow.update({"shadow": True, "early_pnl": done.get("pnl"), "early_exit_time": now.isoformat()})
                state.setdefault("shadows", []).append(shadow)
        rows.append(row)
    state["checkin"] = {"last": now.isoformat(), "count": (state.get("checkin") or {}).get("count", 0) + 1,
                        "model": MODEL, "acted": sum(r["acted"] for r in rows), "reviewed": len(rows)}
    TL.append(os.path.join(log_dir, f"{market}_checkins.jsonl"), rows)
    return rows


def shadow_done(done, market, now, log_dir):
    """A shadow (a position Claude closed early) has now exited under the normal rules."""
    early = done.get("early_pnl")
    TL.append(os.path.join(log_dir, f"{market}_checkins.jsonl"), [{
        "kind": "shadow_outcome", "t": now.isoformat(), "market": market, "id": done["id"], "label": done.get("label"),
        "early_exit_time": done.get("early_exit_time"), "early_pnl": early, "shadow_pnl": done.get("pnl"),
        "shadow_reason": done.get("reason"),
        "claude_edge": TL.rnd(early - done["pnl"], 2) if early is not None and done.get("pnl") is not None else None}])
