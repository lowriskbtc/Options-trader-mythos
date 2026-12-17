import json
import datetime as dt

import pandas as pd

from perps import paper
from perps.setups import status, past_trigger_atr

NOW = dt.datetime(2026, 12, 16, 15, 0, tzinfo=dt.timezone.utc)
MS = int(NOW.timestamp() * 1000)


def m(**kw):
    base = dict(price=100.0, sma20=99.0, sma50=95.0, atr=1.0, next_high20=101.0, next_low20=94.0, rsi=60, vol_ratio=1.2, atr_pct=1.0)
    base.update(kw)
    return base


def test_status_long_and_short():
    assert status("breakout_long", m(), 100.5)[0] == "ready"
    assert status("breakout_long", m(), 101.3)[0] == "triggered"
    assert status("breakout_long", m(), 102.0)[0] == "gapped"
    assert status("breakout_long", m(), 94.0)[0] == "invalid"
    s = m(sma50=105.0, sma20=101.0)
    assert status("breakdown_short", s, 95.0)[0] == "ready"
    assert status("breakdown_short", s, 93.8)[0] == "triggered"
    assert status("breakdown_short", s, 106.0)[0] == "invalid"
    assert past_trigger_atr("breakdown_short", s, 93.0) == 1.0
    # failed rally: trigger 0.5 ATR under the 20 MA
    r = m(price=100.0, sma20=100.0, sma50=104.0)
    assert status("rally_short", r, 99.8)[0] == "ready"
    assert status("rally_short", r, 99.4)[0] == "triggered"
    assert status("rally_short", r, 101.5)[0] == "invalid"


class FakeHL:
    def __init__(self, bars):
        self.bars = bars   # list of (low, high)

    def candles(self, coin, interval, start, end):
        rows = [{"t": start + i * 900_000, "Low": lo, "High": hi} for i, (lo, hi) in enumerate(self.bars)]
        return pd.DataFrame(rows)


MK = {"BTC": {"coin": "BTC", "mid": 100.0, "mark": 100.0, "impact_ask": 100.05, "impact_bid": 99.95, "funding_hr": 0.0001, "max_leverage": 40}}


def results(status="triggered", side="long", key="breakout_long"):
    return {"scans": {key: {"label": "Breakout", "side": side, "hits": [{"coin": "BTC", "status": status, "metrics": m(atr=1.0)}]}}}


def S(**kw):
    return {**paper.DEFAULTS, "enabled": True, **kw}


def open_one(tmp, side="long", key="breakout_long"):
    path = str(tmp / "p.json")
    st = paper.step(FakeHL([]), results(side=side, key=key), MK, NOW, S(), path)
    return path, st


def test_entry_at_impact_price_with_fee(tmp_path):
    path, st = open_one(tmp_path)
    p = st["positions"][0]
    assert p["entry"] == 100.05 and p["lev"] == 3 and abs(p["size"] - 1500 / 100.05) < 1e-9
    assert round(p["stop"], 4) == round(100.05 - 1.5, 4) and round(p["target"], 4) == round(100.05 + 3, 4)
    assert round(st["cash"], 4) == round(10000 - 500 - 1500 * 0.00045, 4)
    (tmp_path / "s").mkdir()
    _, sh = open_one(tmp_path / "s", side="short", key="breakdown_short")
    q = sh["positions"][0]
    assert q["entry"] == 99.95 and q["stop"] > q["entry"] > q["target"] and q["liq"] > q["stop"]


def test_stop_caught_between_runs_and_stop_wins_ties(tmp_path):
    path, _ = open_one(tmp_path)
    later = NOW + dt.timedelta(minutes=30)
    st = paper.step(FakeHL([(99.9, 100.2), (98.4, 103.2)]), results(status="ready"), MK, later, S(), path)
    c = st["closed"][0]
    assert c["reason"].startswith("stop") and c["pnl"] < 0
    assert abs(c["exit"] - c["stop"] * (1 - 5 / 10_000)) < 1e-9     # stop level less 5 bps of slippage
    rows = [json.loads(l) for l in open(tmp_path / "logs" / "perps_trades.jsonl")]
    r = rows[-1]
    assert r["coin"] == "BTC" and r["exit_kind"] == "stop" and not r["win"]
    assert abs(r["r"] - (-1.0)) < 0.1                                  # about one R lost, after costs
    assert r["mae_pct"] < 0 and r["mfe_pct"] > 0 and r["costs"] > 0 and r["features"]
    assert r["closed"] != r["logged"]                                   # time of the candle, not of the run


def test_stop_gap_fills_at_open(tmp_path):
    path, _ = open_one(tmp_path)
    later = NOW + dt.timedelta(minutes=30)

    class Gap(FakeHL):
        def candles(self, coin, interval, start, end):
            return pd.DataFrame([{"t": start, "Open": 97.0, "Low": 96.5, "High": 97.2}])

    c = paper.step(Gap([]), results(status="ready"), MK, later, S(), path)["closed"][0]
    assert abs(c["exit"] - 97.0 * (1 - 5 / 10_000)) < 1e-9


def test_trade_log_backfills_earlier_trades(tmp_path):
    path, _ = open_one(tmp_path)
    later = NOW + dt.timedelta(minutes=30)
    paper.step(FakeHL([(98.4, 100.2)]), results(status="ready"), MK, later, S(), path)
    log = tmp_path / "logs" / "perps_trades.jsonl"
    log.unlink()
    paper.step(FakeHL([]), results(status="ready"), MK, later + dt.timedelta(minutes=15), S(), path)
    assert len(log.read_text().splitlines()) == 1


def test_target_and_funding(tmp_path):
    path, _ = open_one(tmp_path)
    later = NOW + dt.timedelta(hours=2)
    st = paper.step(FakeHL([(100.0, 100.5), (100.4, 103.2)]), results(status="gapped"), MK, later, S(), path)
    c = st["closed"][0]
    assert c["reason"].startswith("target") and c["pnl"] > 0
    assert c["funding_paid"] > 0          # long pays positive funding: 0.01%/h x 2h x ~$1500


def test_short_receives_positive_funding_and_time_exit(tmp_path):
    (tmp_path / "s").mkdir()
    path, _ = open_one(tmp_path / "s", side="short", key="breakdown_short")
    later = NOW + dt.timedelta(hours=49)
    st = paper.step(FakeHL([(99.5, 100.3)]), results(status="ready", side="short", key="breakdown_short"), MK, later, S(), path)
    c = st["closed"][0]
    assert c["reason"] == "held 48 hours" and c["funding_paid"] < 0 and c["exit"] == 100.05


def test_liquidation_before_stop_when_leverage_is_high(tmp_path):
    path = str(tmp_path / "p.json")
    paper.step(FakeHL([]), results(), {"BTC": {**MK["BTC"], "max_leverage": 20}}, NOW, S(leverage=20, stop_atr=10), path)
    st = paper.step(FakeHL([(94.0, 100.1)]), results(status="ready"), MK, NOW + dt.timedelta(minutes=20), S(leverage=20, stop_atr=10), path)
    c = st["closed"][0]
    assert c["reason"] == "liquidated" and c["pnl"] <= -500


def test_invalid_exit_cooldown_and_off(tmp_path):
    path, _ = open_one(tmp_path)
    st = paper.step(FakeHL([(99.9, 100.3)]), results(status="invalid"), MK, NOW + dt.timedelta(minutes=20), S(), path)
    assert st["closed"][0]["reason"] == "setup turned invalid"
    st = paper.step(FakeHL([]), results(), MK, NOW + dt.timedelta(minutes=40), S(), path)
    assert not st["positions"]            # cooldown keeps it from buying back
    st = paper.step(FakeHL([]), results(), MK, NOW + dt.timedelta(hours=20), S(enabled=False), path)
    assert not st["positions"]


def test_toggle(tmp_path):
    sp, stp = str(tmp_path / "s.json"), str(tmp_path / "st.json")
    paper.toggle("on", sp, stp)
    assert paper.load_settings(sp)["enabled"]
    paper.toggle("reset", sp, stp)
    assert paper.load_state(paper.load_settings(sp), stp)["cash"] == 10000


def test_clean_keeps_small_numbers():
    from perps.run import clean
    out = clean({"funding_hr": 0.0000342, "atr": 0.0000363, "px": 97012.123456})
    assert out["funding_hr"] == 3.42e-05 and out["atr"] == 3.63e-05 and out["px"] == 97012.1


def test_market_sentiment():
    import datetime as dt
    from perps import sentiment
    now = dt.datetime(2026, 12, 16, 17, 0, tzinfo=dt.timezone.utc)
    mk = lambda c, px, prev, f=0.0, v=5e7: {"coin": c, "delisted": False, "mid": px, "mark": px, "prev_day": prev,
                                           "funding_hr": f, "oi_usd": 1e8, "vol24_usd": v}
    down = [mk("BTC", 90000, 95000, -2e-5), mk("ETH", 3000, 3200, -2e-5), mk("SOL", 100, 110), mk("DUST", 1, 2, v=10)]
    snaps = {"BTC": {"price": 90000, "sma20": 92000, "sma50": 94000}, "ETH": {"price": 3000, "sma20": 3100, "sma50": 3150}}
    s = sentiment.compute(down, snaps, now, prev_history=[{"t": 1, "score": 10, "up_pct": 50}],
                          fng={"value": 22, "label": "Extreme Fear", "updated": 0})
    assert s["markets"] == 3 and s["up"] == 0 and s["score"] < -35 and s["label"] == "Risk-off"
    assert "below its 20- and 50-hour averages" in s["summary"] and "Extreme Fear" in s["summary"]
    assert [p["score"] for p in s["history"]] == [10, s["score"]]
    up = [mk("BTC", 99000, 95000, 3e-5), mk("ETH", 3300, 3200, 3e-5)]
    snaps = {"BTC": {"price": 99000, "sma20": 97000, "sma50": 96000}, "ETH": {"price": 3300, "sma20": 3200, "sma50": 3100}}
    assert sentiment.compute(up, snaps, now)["label"] == "Risk-on"
    assert sentiment.compute([], {}, now) is None


def test_signal_log_episodes_and_labels(tmp_path):
    from perps import signals
    t0 = dt.datetime(2026, 12, 17, 12, 0, tzinfo=dt.timezone.utc)
    res = lambda st: {"scans": {"breakout_long": {"side": "long", "hits": [
        {"coin": "BTC", "status": st, "metrics": {**m(atr=1.0), "price": 100.0}}]}}, "sentiment": {"score": 5}}
    d = str(tmp_path)
    assert [r["event"] for r in signals.log(res("ready"), MK, t0, (), d)] == ["seen"]
    assert signals.log(res("ready"), MK, t0 + dt.timedelta(minutes=15), (), d) == []       # nothing new
    rows = signals.log(res("triggered"), MK, t0 + dt.timedelta(minutes=30), {"BTC"}, d)
    assert rows[0]["event"] == "triggered" and rows[0]["entered"] and rows[0]["episode"] == 1
    assert signals.log(res("ready"), MK, t0 + dt.timedelta(hours=5), (), d)[0]["event"] == "seen"   # new episode

    class H:
        def candles(self, coin, interval, start, end):
            t = [start + 3_600_000 * (i + 1) for i in range(50)]
            hi = [100.5 + i * 0.1 for i in range(50)]      # drifts up: +3 ATR by about hour 25
            return pd.DataFrame({"t": t, "Open": hi, "High": hi, "Low": [h - 0.8 for h in hi], "Close": hi})

    out = signals.label(H(), t0 + dt.timedelta(hours=60), d)
    first = {r["sid"]: r for r in out}[1]
    assert first["first_hit"] == "target" and first["ret_48h_atr"] > 3 and first["mae_atr"] > -1.5
    assert len(open(tmp_path / "perps_labels.jsonl").read().splitlines()) == len(out)
