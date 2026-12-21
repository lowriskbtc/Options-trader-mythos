"""Append-only research logs, shared by the options and perps paper traders.

Everything goes to docs/data/logs/ as JSON Lines (one JSON object per line), so the files only
ever grow, are easy to load (pandas.read_json(path, lines=True)) and are published with the site:

  <market>_trades.jsonl    one row per closed paper trade: entry, exit, fees, funding, gross and
                           net P&L, R multiple, best/worst price while open, hold time, the numbers
                           the setup was entered on, and the rules version
  <market>_signals.jsonl   one row each time a setup is first seen, triggers, gaps or breaks,
                           whether or not a paper trade was taken (the unbiased sample for ML)
  <market>_labels.jsonl    what price did after each signal (forward returns, best/worst move,
                           whether the target or the stop came first), joined to signals by "sid"

Nothing here places or suggests an order.
"""
import json
import math
import os

LOG_DIR = "docs/data/logs"


def path_for(base_dir, name):
    return os.path.join(base_dir, name)


def append(path, rows):
    rows = [r for r in rows if r]
    if not rows:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":"), default=_default) + "\n")


def read(path):
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, separators=(",", ":"), default=_default)


def _default(o):
    try:
        return float(o)
    except (TypeError, ValueError):
        return str(o)


def rnd(v, n=4):
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else round(v, n)


def summary(values):
    """Mean with a rough 95% range (normal approximation), for 'is this edge real yet?'."""
    vals = [float(v) for v in values if v is not None]
    n = len(vals)
    if not n:
        return {"n": 0}
    mean = sum(vals) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else None
    half = 1.96 * sd / math.sqrt(n) if sd is not None else None
    return {"n": n, "mean": rnd(mean), "sd": rnd(sd), "low": rnd(mean - half) if half is not None else None,
            "high": rnd(mean + half) if half is not None else None}


def paper_summary(st, value, now, tz="America/New_York"):
    """A small summary of a paper account for the Home screen widget: value, total P&L since the start,
    and today's P&L since midnight Eastern (against the last value recorded before midnight)."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    midnight = now.astimezone(ZoneInfo(tz)).replace(hour=0, minute=0, second=0, microsecond=0)
    start = st.get("starting_cash") or (st.get("settings") or {}).get("starting_cash") or 10000.0
    base = None
    for e in st.get("equity", []):
        try:
            if dt.datetime.fromisoformat(e["t"]) < midnight:
                base = e["equity"]
        except (KeyError, TypeError, ValueError):
            continue
    base = start if base is None else base
    return {"on": bool((st.get("settings") or {}).get("enabled")), "value": round(value, 2),
            "pl": round(value - start, 2), "day_pl": round(value - base, 2), "open": len(st.get("positions", [])),
            "day_start": midnight.isoformat()}
