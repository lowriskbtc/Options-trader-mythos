"""Hyperliquid public market data (the /info endpoint): no key, no wallet, read only.

Same calls HLPRO2 makes through the SDK (candles_snapshot, l2_snapshot,
meta_and_asset_ctxs), done with plain HTTP so the scanner needs no SDK.
"""
import json
import math
import time
import urllib.request

import numpy as np
import pandas as pd

API = "https://api.hyperliquid.xyz/info"
INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}


def _f(x, default=None):
    try:
        v = float(x)
        return default if math.isnan(v) else v
    except (TypeError, ValueError):
        return default


class HL:
    name = "Hyperliquid public API (live)"

    def _post(self, body, tries=3):
        data = json.dumps(body).encode()
        for attempt in range(tries):
            try:
                req = urllib.request.Request(API, data=data, method="POST",
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    return json.load(r)
            except Exception as e:
                if attempt == tries - 1:
                    raise
                print(f"  HL retry {attempt + 1} ({body.get('type')}): {e}")
                time.sleep(2 * (attempt + 1))

    def markets(self):
        """Every perp with its live context: mark, mid, funding (per hour), open interest, 24h volume."""
        meta, ctxs = self._post({"type": "metaAndAssetCtxs"})
        out = []
        for u, c in zip(meta.get("universe", []), ctxs):
            mark = _f(c.get("markPx"))
            impact = c.get("impactPxs") or [None, None]
            out.append({
                "coin": u["name"], "max_leverage": int(u.get("maxLeverage") or 1),
                "delisted": bool(u.get("isDelisted")), "mark": mark, "mid": _f(c.get("midPx"), mark),
                "funding_hr": _f(c.get("funding"), 0.0), "oi_usd": (_f(c.get("openInterest"), 0.0) or 0.0) * (mark or 0),
                "vol24_usd": _f(c.get("dayNtlVlm"), 0.0), "prev_day": _f(c.get("prevDayPx")),
                "impact_bid": _f(impact[0]), "impact_ask": _f(impact[1]),
            })
        return out

    def candles(self, coin, interval, start_ms, end_ms):
        rows = self._post({"type": "candleSnapshot", "req": {"coin": coin, "interval": interval,
                                                             "startTime": int(start_ms), "endTime": int(end_ms)}})
        if not rows:
            return None
        df = pd.DataFrame([{"t": r["t"], "T": r.get("T", r["t"] + INTERVAL_MS.get(interval, 0) - 1),
                            "Open": _f(r["o"]), "High": _f(r["h"]), "Low": _f(r["l"]), "Close": _f(r["c"]),
                            "Volume": _f(r["v"], 0.0)} for r in rows])
        df.index = pd.to_datetime(df["t"], unit="ms", utc=True)
        return df

    def book(self, coin):
        """Best bid, best ask and spread in basis points (as HLPRO2's _ob_imbalance)."""
        b = self._post({"type": "l2Book", "coin": coin})
        levels = (b or {}).get("levels") or []
        if len(levels) < 2 or not levels[0] or not levels[1]:
            return None
        bid, ask = float(levels[0][0]["px"]), float(levels[1][0]["px"])
        mid = (bid + ask) / 2
        return {"bid": bid, "ask": ask, "mid": mid, "spread_bps": (ask - bid) / mid * 10_000 if mid else None}


class MockHL:
    """Deterministic fake market for tests and sample data."""
    name = "SAMPLE DATA (mock Hyperliquid)"

    def __init__(self, n=30, seed=3, now_ms=None):
        self.rng = np.random.default_rng(seed)
        self.now_ms = now_ms or int(time.time() * 1000) // 3_600_000 * 3_600_000 + 1_200_000
        self.coins = ["BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE", "ADA", "LINK"] + [f"DEMO{i}" for i in range(n - 8)]
        self._bars = {c: self._walk(c) for c in self.coins}

    def _walk(self, coin, bars=400):
        r = self.rng
        p0 = {"BTC": 97000, "ETH": 3600, "SOL": 210, "HYPE": 38}.get(coin, r.uniform(0.2, 80))
        regime = np.repeat(r.uniform(0.4, 1.6, bars // 24 + 1), 24)[:bars]
        rets = r.normal(r.normal(0, 0.0006), 0.006, bars) * regime
        close = p0 * np.exp(np.cumsum(rets))
        hi = close * (1 + np.abs(r.normal(0, 0.003, bars)))
        lo = close * (1 - np.abs(r.normal(0, 0.003, bars)))
        vol = r.uniform(1e3, 1e5) * np.exp(r.normal(0, 0.4, bars)) * regime
        t0 = self.now_ms // 3_600_000 * 3_600_000 - (bars - 1) * 3_600_000
        t = [t0 + i * 3_600_000 for i in range(bars)]
        df = pd.DataFrame({"t": t, "T": [x + 3_599_999 for x in t], "Open": close, "High": hi, "Low": lo, "Close": close, "Volume": vol})
        df.index = pd.to_datetime(df["t"], unit="ms", utc=True)
        return df

    def markets(self):
        out = []
        for c in self.coins:
            px = float(self._bars[c]["Close"].iloc[-1])
            out.append({"coin": c, "max_leverage": 40 if c in ("BTC", "ETH") else 10, "delisted": False,
                        "mark": px, "mid": px, "funding_hr": float(self.rng.normal(0.0000125, 0.00002)),
                        "oi_usd": float(self.rng.uniform(5e6, 2e9)), "vol24_usd": float(self.rng.uniform(1e7, 3e9)),
                        "prev_day": px * 0.99, "impact_bid": px * 0.9998, "impact_ask": px * 1.0002})
        return out

    def candles(self, coin, interval, start_ms, end_ms):
        df = self._bars[coin]
        df = df[(df["t"] >= start_ms) & (df["t"] <= end_ms)]
        if interval != "1h":   # finer candles: split each hour's range evenly
            return df
        return df

    def book(self, coin):
        px = float(self._bars[coin]["Close"].iloc[-1])
        return {"bid": px * 0.99995, "ask": px * 1.00005, "mid": px, "spread_bps": 1.0}
