import datetime as dt
import json

import pandas as pd

from perps import correct as K
from perps import paper

S = lambda: {**paper.DEFAULTS, "enabled": True}
T0 = dt.datetime(2026, 12, 23, 3, 45, tzinfo=dt.timezone.utc)
MS = int(T0.timestamp() * 1000)


class HL:
    """1-minute candles from start: each (low, high)."""
    def __init__(self, path):
        self.path = path

    def candles(self, coin, iv, start, end):
        step = 60_000 if iv == "1m" else 300_000
        rows = [{"t": start + i * step, "Open": (lo + hi) / 2, "Low": lo, "High": hi} for i, (lo, hi) in enumerate(self.path[coin])]
        return pd.DataFrame(rows)


def pos(i, coin, side, entry, stop, target, liq, opened=T0, **kw):
    return {"id": i, "coin": coin, "setup": "x", "side": side, "lev": 3, "entry": entry, "size": 1500 / entry, "margin": 500,
            "entry_fee": 0.675, "stop": stop, "target": target, "liq": liq, "stop_atr": 1.5, "target_atr": 3.0, "atr": 1,
            "opened": opened.isoformat(), "opened_ms": int(opened.timestamp() * 1000), "funding_paid": 10.0,
            "label": f"{coin} {side} 3x", "at_entry": {}, **kw}


def test_correction_applies_the_first_level_touched(tmp_path, monkeypatch):
    monkeypatch.setattr(K, "LOGS", str(tmp_path / "logs"))
    old_exit = T0 + dt.timedelta(hours=4)
    init = {**pos(1, "INIT", "short", 0.168, 0.209, 0.087, 0.196), "exit": 0.204, "exit_time": old_exit.isoformat(),
            "reason": "setup turned invalid", "pnl": -348.24, "pnl_pct": -69.6, "exit_fee": 0.8,
            "mood_exits": {"20": {"t": (T0 + dt.timedelta(hours=3)).isoformat(), "pnl_if_closed": -219.0}}}
    keep = {**pos(2, "BTC", "long", 100.0, 98.0, 104.0, 70.0), "exit": 104 * 0.9995, "exit_time": (T0 + dt.timedelta(milliseconds=59999)).isoformat(),
            "reason": "target 3 ATR reached", "pnl": round(paper.upnl(pos(2, "BTC", "long", 100.0, 98, 104, 70), 104 * 0.9995) - 1500 * 1.04 * 0.9995 * 4.5e-4 - 0.675 - 10, 2), "pnl_pct": 1, "exit_fee": 0.7}
    still = pos(3, "DOGE", "long", 0.05, 0.048, 0.054, 0.035, opened=T0 + dt.timedelta(hours=1))
    st = {"cash": 8000.0, "starting_cash": 10000.0, "positions": [still], "closed": [init, keep],
          "equity": [{"t": (T0 + dt.timedelta(minutes=m)).isoformat(), "equity": 10000.0} for m in (0, 10, 300)],
          "events": [{"t": old_exit.isoformat(), "text": "Closed INIT short 3x at $0.204: setup turned invalid, −$348.24"}]}
    hl = HL({"INIT": [(0.167, 0.169), (0.17, 0.199), (0.19, 0.21)],           # liquidation in the second minute
             "BTC": [(99.5, 100.5), (100, 104.2)],                             # the same target: unchanged
             "DOGE": [(0.0499, 0.0501), (0.0479, 0.05)]})                      # stop touched while open
    now = T0 + dt.timedelta(hours=6)
    cash0 = st["cash"]
    rows = K.correct(st, hl, S(), now)
    c = next(x for x in st["closed"] if x["id"] == 1)
    assert c["reason"] == "liquidated" and c["corrected"]["pnl"] == -348.24 and c["pnl"] < -500
    assert c["exit_time"] < (T0 + dt.timedelta(minutes=5)).isoformat()
    assert next(x for x in st["closed"] if x["id"] == 2).get("corrected") is None
    d = next(x for x in st["closed"] if x["id"] == 3)
    assert d["reason"].startswith("stop") and not st["positions"] and d["corrected"]["reason"] == "still open"
    assert abs(st["cash"] - cash0 - ((c["pnl"] + 348.24) + 500 + (d["pnl"] + 0.675 + d["funding_paid"]) + (10 - d["funding_paid"]))) < 0.02
    assert st["equity"][0]["equity"] == 10000.0 and st["equity"][2]["equity"] == round(10000 + c["pnl"] + 348.24, 2)
    assert "[corrected: liquidated" in st["events"][-1]["text"] and st["events"][0]["text"].startswith("Corrected 1 past trade")
    logs = tmp_path / "logs"
    assert [r["kind"] for r in map(json.loads, open(logs / "perps_corrections.jsonl"))] == ["trade", "trade", "summary"]
    trades = [json.loads(l) for l in open(logs / "perps_trades.jsonl")]
    assert {t["id"] for t in trades} == {1, 3} and all("corrected" in t for t in trades)
    mood = json.loads(open(logs / "perps_mood_exits.jsonl").read())
    assert mood["void"] and mood["mood_edge"] is None
    assert K.correct(st, hl, S(), now) == []          # runs once


def test_liquidation_check_is_applied_to_earlier_trades(tmp_path, monkeypatch):
    monkeypatch.setattr(K, "LOGS", str(tmp_path / "logs"))
    e = 0.168
    init = {**pos(1, "INIT", "short", e, e * 1.242, e * 0.516, e * (1 + 1 / 3 - 1 / 6)), "exit": e * 1.1667,
            "exit_time": (T0 + dt.timedelta(minutes=4)).isoformat(), "reason": "liquidated", "pnl": -510.675 - 10, "pnl_pct": -104,
            "exit_fee": 0, "corrected": {"exit": 0.2039, "exit_time": (T0 + dt.timedelta(minutes=5)).isoformat(),
                                         "reason": "setup turned invalid", "pnl": -348.24, "funding_paid": 10.0}}
    st = {"cash": 8000.0, "positions": [], "closed": [init], "equity": [{"t": (T0 + dt.timedelta(minutes=10)).isoformat(), "equity": 9000.0}],
          "events": [{"t": init["exit_time"], "text": "Closed INIT short 3x at $0.196: liquidated"}]}
    hl = HL({"INIT": [(0.167, 0.169), (0.17, 0.199), (0.19, 0.2039), (0.2, 0.2039), (0.2, 0.2039), (0.2, 0.2039)]})
    rows = K.liq_check(st, hl, S(), T0 + dt.timedelta(hours=1))
    c = st["closed"][0]
    assert c["lev"] == 2 and c["label"] == "INIT short 2x" and c["reason"] == "setup turned invalid" and c["exit"] == 0.2039
    want = -(0.2039 - e) * (1000 / e) - 1000 / 1500 * 0.675 - abs(0.2039 * 1000 / e) * 4.5e-4 - 10 * 2 / 3
    assert abs(c["pnl"] - want) < 0.02 and c["liq_corrected"]["pnl"] == -520.675
    assert abs(st["cash"] - (8000 + c["pnl"] + 520.675)) < 0.02 and abs(st["equity"][0]["equity"] - (9000 + c["pnl"] + 520.675)) < 0.02
    assert "[liquidation check: 2x" in st["events"][-1]["text"] and rows[-1]["kind"] == "summary"
    assert K.liq_check(st, hl, S(), T0 + dt.timedelta(hours=1)) == []
