import json

from scanner import insights


def res(key="breakout", status="ready", price=48.0, contracts=None, side="call"):
    m = {"price": 47.5, "sma20": 47.0, "sma50": 45.0, "rsi": 61, "vol_ratio": 1.1, "bb_rank": 10,
         "next_high20": 49.5, "high20": 49.5, "next_low20": 44.0, "low20": 44.0}
    h = {"ticker": "VZ", "status": status, "metrics": m, "live": {"price": price},
         "contracts": contracts if contracts is not None else [
             {"strike": 48, "expiry": "2026-12-24", "dte": 9, "bid": 1, "ask": 1.05, "spread_pct": 4.9, "open_interest": 900, "passes": True, "fail_reasons": []}]}
    return {"pullback_band_pct": 2, "chase_pct": 2, "scans": {key: {"label": key, "side": side, "hits": [h]}}}


def read(r):
    k = next(iter(r["scans"]))
    return insights.rule_read(k, r["scans"][k]["side"], r["scans"][k]["hits"][0], r)


def test_rule_reads_cover_each_status():
    assert "below its 20-day high of $49.50" in read(res()) and "Tradable" in read(res())
    assert "fresh-trigger zone" in read(res(status="triggered", price=50.0))
    assert "chasing" in read(res(status="gapped", price=51.5))
    assert "no longer holds" in read(res(status="invalid", price=44.0))
    assert "bounce above $47.94" in read(res(key="pullback", price=47.2))
    assert "20-day low of $44.00" in read(res(key="breakdown", side="put", price=44.5))
    bad = [{"strike": 48, "expiry": "2026-12-24", "spread_pct": 18.0, "open_interest": 9, "passes": False, "fail_reasons": ["OI 9 ≤ 500"]}]
    assert "skip it" in read(res(contracts=bad))
    assert "can't take it" in read(res(contracts=[]))


def test_claude_reads_used_when_key_set(monkeypatch):
    class R:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return json.dumps({"content": [{"type": "text", "text": '{"VZ": "Claude says hi."}'}]}).encode()
    monkeypatch.setattr(insights.urllib.request, "urlopen", lambda req, timeout: R())
    monkeypatch.setattr(insights.json, "load", lambda r: json.loads(r.read()))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    r = insights.add(res())
    h = r["scans"]["breakout"]["hits"][0]
    assert h["insight"] == "Claude says hi." and h["insight_by"] == "claude"


def test_falls_back_without_key_or_on_error(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    h = insights.add(res())["scans"]["breakout"]["hits"][0]
    assert h["insight_by"] == "rules"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    def boom(*a, **k): raise OSError("down")
    monkeypatch.setattr(insights.urllib.request, "urlopen", boom)
    assert insights.add(res())["scans"]["breakout"]["hits"][0]["insight_by"] == "rules"
