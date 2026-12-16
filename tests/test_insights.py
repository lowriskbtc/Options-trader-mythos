import datetime as dt
import json

import pytest

from scanner import ask, insights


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


def _fake_claude(monkeypatch, text='{"VZ": "Claude says hi."}'):
    class R:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return json.dumps({"content": [{"type": "text", "text": text}]}).encode()
    calls = []
    monkeypatch.setattr(insights.urllib.request, "urlopen", lambda req, timeout: calls.append(1) or R())
    monkeypatch.setattr(insights.json, "load", lambda r: json.loads(r.read()))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    return calls


NOW = dt.datetime(2026, 12, 16, 15, 0, tzinfo=dt.timezone.utc)


def test_scans_never_call_claude(monkeypatch):
    calls = _fake_claude(monkeypatch)
    h = insights.add(res(), saved={}, now=NOW)["scans"]["breakout"]["hits"][0]
    assert h["insight_by"] == "rules" and not calls


def test_ask_saves_reads_and_scans_reuse_them(monkeypatch):
    calls = _fake_claude(monkeypatch)
    saved = ask.ask("options", res(), NOW)
    assert calls and saved["reads"]["breakout:VZ"]["read"] == "Claude says hi."
    later = NOW + dt.timedelta(hours=3)
    h = insights.add(res(), saved=saved["reads"], now=later)["scans"]["breakout"]["hits"][0]
    assert h["insight_by"] == "claude" and h["insight"] == "Claude says hi."
    # the setup changed status, or the read is too old: back to the built-in read
    assert insights.add(res(status="triggered", price=50.0), saved=saved["reads"], now=later)["scans"]["breakout"]["hits"][0]["insight_by"] == "rules"
    old = NOW + dt.timedelta(hours=25)
    assert insights.add(res(), saved=saved["reads"], now=old)["scans"]["breakout"]["hits"][0]["insight_by"] == "rules"


def test_ask_main_writes_file_and_needs_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        ask.main(["--market", "options", "--out", str(tmp_path / "r.json")])
    _fake_claude(monkeypatch)
    src = tmp_path / "results.json"
    src.write_text(json.dumps(res()))
    monkeypatch.setattr(ask.C, "OUTPUT_PATH", str(src))
    out = tmp_path / "r.json"
    ask.main(["--market", "options", "--out", str(out)])
    data = json.loads(out.read_text())
    assert data["options"]["reads"]["breakout:VZ"]["status"] == "ready"
