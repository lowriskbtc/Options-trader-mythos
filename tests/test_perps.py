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
    paper.step(FakeHL([]), results(), {"BTC": {**MK["BTC"], "max_leverage": 20}}, NOW, S(leverage=20, stop_atr=10, liq_buffer=0), path)
    st = paper.step(FakeHL([(94.0, 100.1)]), results(status="ready"), MK, NOW + dt.timedelta(minutes=20), S(leverage=20, stop_atr=10, liq_buffer=0), path)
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


def test_claude_checkin_closes_and_scores_with_shadow(tmp_path, monkeypatch):
    from scanner import checkin
    path, st = open_one(tmp_path)
    pid = str(st["positions"][0]["id"])
    seen = []
    monkeypatch.setattr(checkin, "ask", lambda items: seen.extend(items) or {pid: {"action": "close", "confidence": 0.9, "reason": "Momentum faded."}})
    later = NOW + dt.timedelta(minutes=30)
    st = paper.step(FakeHL([(100.0, 100.4)]), results(status="ready"), MK, later, S(), path, checkin=True)
    assert not st["positions"] and st["closed"][0]["reason"].startswith("Claude check-in") and len(st["shadows"]) == 1
    assert seen[0]["exit_now"] == MK["BTC"]["impact_bid"] and "r_if_closed_now" in seen[0]
    # the shadow keeps following the rules and gets stopped out later: holding would have lost more
    st = paper.step(FakeHL([(98.4, 100.2)]), results(status="ready"), MK, later + dt.timedelta(minutes=15), S(), path)
    assert not st["shadows"]
    rows = [json.loads(l) for l in open(tmp_path / "logs" / "perps_checkins.jsonl")]
    assert rows[0]["kind"] == "decision" and rows[0]["acted"]
    out = rows[-1]
    assert out["kind"] == "shadow_outcome" and out["claude_edge"] > 0 and out["shadow_reason"].startswith("stop")
    assert len(open(tmp_path / "logs" / "perps_trades.jsonl").read().splitlines()) == 1      # shadows aren't real trades


def test_claude_checkin_holds_below_confidence(tmp_path, monkeypatch):
    from scanner import checkin
    path, st = open_one(tmp_path)
    pid = str(st["positions"][0]["id"])
    monkeypatch.setattr(checkin, "ask", lambda items: {pid: {"action": "close", "confidence": 0.5, "reason": "Maybe."}})
    st = paper.step(FakeHL([(100.0, 100.4)]), results(status="ready"), MK, NOW + dt.timedelta(minutes=30), S(), path, checkin=True)
    assert st["positions"][0]["claude"]["action"] == "close" and not st["positions"][0]["claude"]["acted"]


def test_checkin_due_rules():
    from scanner import checkin
    ET = dt.timezone(dt.timedelta(hours=-5))
    cs = checkin.settings_of({})
    st = {"positions": [{"id": 1}]}
    t = dt.datetime(2026, 12, 21, 11, 40, tzinfo=ET)
    assert checkin.due(st, cs, t, "options") and not checkin.due(st, cs, t.replace(hour=11, minute=0), "options")
    st["checkin"] = {"last": t.isoformat()}
    assert not checkin.due(st, cs, t + dt.timedelta(minutes=30), "options")
    assert checkin.due(st, cs, t.replace(hour=15, minute=20), "options")
    assert not checkin.due(st, cs, t + dt.timedelta(hours=3), "perps") and checkin.due(st, cs, t + dt.timedelta(hours=4), "perps")
    assert not checkin.due({"positions": []}, cs, t, "perps", force=True)


def test_mood_exit_shadow_logs_but_never_closes(tmp_path):
    path = str(tmp_path / "p.json")
    res = lambda score, status="triggered": {**results(status=status), "sentiment": {"score": score, "label": "x"}}
    st = paper.step(FakeHL([]), res(60), MK, NOW, S(), path)
    assert st["positions"][0]["at_entry"]["mood"] == 60
    # mood falls 35 points against the long: the 20 and 30 swings trigger, nothing closes
    st = paper.step(FakeHL([(99.9, 100.1)]), res(25, "ready"), MK, NOW + dt.timedelta(minutes=15), S(), path)
    p = st["positions"][0]
    assert set(p["mood_exits"]) == {"20", "30"} and len(st["closed"]) == 0
    assert p["mood_exits"]["30"]["price"] == 99.95 and p["mood_exits"]["30"]["pnl_if_closed"] < 0
    # a later, bigger swing adds 45 but keeps the first prices
    st = paper.step(FakeHL([(99.9, 100.1)]), res(0, "ready"), MK, NOW + dt.timedelta(minutes=30), S(), path)
    assert set(st["positions"][0]["mood_exits"]) == {"20", "30", "45"}
    # the target is hit: one result row per swing, with the real outcome beside it
    st = paper.step(FakeHL([(100.0, 104.0)]), res(0, "ready"), MK, NOW + dt.timedelta(minutes=45), S(), path)
    assert st["closed"][0]["reason"].startswith("target")
    logs = [json.loads(l) for l in open(tmp_path / "logs" / "perps_mood_exits.jsonl")]
    assert [r["kind"] for r in logs] == ["trigger"] * 3 + ["result"] * 3
    r30 = [r for r in logs if r["kind"] == "result" and r["swing"] == 30][0]
    assert r30["final_pnl"] > 0 and r30["mood_edge"] == round(r30["pnl_if_closed"] - r30["final_pnl"], 2) and r30["mood_edge"] < 0
    trade = json.loads(open(tmp_path / "logs" / "perps_trades.jsonl").read().splitlines()[-1])
    assert set(trade["mood_exits"]) == {"20", "30", "45"}
    # a short is the mirror: the mood rising is against it
    (tmp_path / "s").mkdir()
    path2 = str(tmp_path / "s" / "p.json")
    paper.step(FakeHL([]), {**results(side="short", key="breakdown_short"), "sentiment": {"score": -50}}, MK, NOW, S(), path2)
    st = paper.step(FakeHL([(99.9, 100.1)]), {**results(status="ready", side="short", key="breakdown_short"), "sentiment": {"score": -25}},
                    MK, NOW + dt.timedelta(minutes=15), S(), path2)
    assert set(st["positions"][0]["mood_exits"]) == {"20"} and st["positions"][0]["mood_exits"]["20"]["price"] == 100.05


def test_candle_in_progress_at_last_check_is_walked(tmp_path):
    path, _ = open_one(tmp_path)
    calls = []

    class HL(FakeHL):
        def candles(self, coin, interval, start, end):
            calls.append((interval, start))
            return super().candles(coin, interval, start, end)

    # the only candle is the one that was forming at the last check; its low goes through the stop
    st = paper.step(HL([(98.0, 100.2)]), results(status="ready"), MK, NOW + dt.timedelta(minutes=15), S(), path)
    assert calls[0][0] == "1m" and calls[0][1] == MS - 60_000
    assert st["closed"] and st["closed"][0]["reason"].startswith("stop")


class NoBars:
    def candles(self, *a):
        return None


def test_mark_past_stop_closes_when_no_candles(tmp_path):
    path, _ = open_one(tmp_path)
    mk = {"BTC": {**MK["BTC"], "mark": 98.0, "mid": 98.0, "impact_bid": 97.9}}
    st = paper.step(NoBars(), results(status="ready"), mk, NOW + dt.timedelta(minutes=15), S(), path)
    c = st["closed"][0]
    assert c["reason"].startswith("stop") and c["exit"] == 97.9


def test_leverage_is_lowered_so_the_stop_comes_before_liquidation(tmp_path):
    # INIT-like: max 3x, a 1.5 ATR stop 24% away. 3x liquidates 16.7% away, 2x 33% away
    mk = {"BTC": {**MK["BTC"], "max_leverage": 3}}
    hit = {"scans": {"breakdown_short": {"label": "Breakdown", "side": "short", "hits": [{"coin": "BTC", "status": "triggered", "metrics": m(atr=16.0)}]}}}
    st = paper.step(FakeHL([]), hit, mk, NOW, S(), str(tmp_path / "p.json"))
    p = st["positions"][0]
    assert p["lev"] == 2 and p["label"] == "BTC short 2x" and "lowered from 3x" in p["lev_note"]
    assert (p["liq"] - p["entry"]) >= 1.25 * (p["stop"] - p["entry"])


def test_trade_is_skipped_when_even_1x_liquidates_first(tmp_path):
    mk = {"BTC": {**MK["BTC"], "max_leverage": 3}}
    hit = {"scans": {"breakout_long": {"label": "Breakout", "side": "long", "hits": [{"coin": "BTC", "status": "triggered", "metrics": m(atr=45.0)}]}}}
    path = str(tmp_path / "p.json")
    st = paper.step(FakeHL([]), hit, mk, NOW, S(), path)
    assert not st["positions"] and st["events"][0]["text"].startswith("Skipped BTC long")
    st = paper.step(FakeHL([]), hit, mk, NOW + dt.timedelta(minutes=15), S(), path)
    assert sum(e["text"].startswith("Skipped") for e in st["events"]) == 1     # once a day


def test_safe_leverage():
    assert paper._safe_leverage(3, 1 / 80, 0.02, 1.25) == 3
    assert paper._safe_leverage(3, 1 / 6, 0.242, 1.25) == 2
    assert paper._safe_leverage(3, 1 / 6, 0.7, 1.25) is None


def test_mood_filter_skips_against_mood_trades_and_follows_them(tmp_path):
    path = str(tmp_path / "p.json")
    res = lambda score, status="triggered": {**results(status=status), "sentiment": {"score": score}}
    st = paper.step(FakeHL([]), res(-40), MK, NOW, S(), path)             # a long while the mood is -40
    assert not st["positions"] and len(st["mood_skips"]) == 1 and st["cash"] == 10_000
    assert st["events"][0]["text"].startswith("Skipped BTC long: the market mood (-40)")
    st = paper.step(FakeHL([]), res(-40), MK, NOW + dt.timedelta(minutes=15), S(), path)
    assert len(st["mood_skips"]) == 1                                      # not skipped twice
    st = paper.step(FakeHL([(100.0, 104.0)]), res(-40, "ready"), MK, NOW + dt.timedelta(minutes=30), S(), path)
    assert not st["mood_skips"] and st["mood_skips_closed"][0]["reason"].startswith("target")
    assert st["mood_skips_closed"][0]["pnl"] > 0 and st["cash"] == 10_000 and not st["closed"]
    row = json.loads(open(tmp_path / "logs" / "perps_mood_skips.jsonl").read())
    assert row["kind"] == "skipped_trade" and row["mood_at_entry"] == -40


def test_mood_filter_lets_with_mood_and_neutral_trades_through(tmp_path):
    for score in (40, 5, -9):
        path = str(tmp_path / f"p{score}.json")
        st = paper.step(FakeHL([]), {**results(), "sentiment": {"score": score}}, MK, NOW, S(), path)
        assert len(st["positions"]) == 1 and not st.get("mood_skips")
    off = paper.step(FakeHL([]), {**results(), "sentiment": {"score": -40}}, MK, NOW, S(mood_filter={"on": False}), str(tmp_path / "off.json"))
    assert len(off["positions"]) == 1
