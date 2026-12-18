"""Market data providers. Yahoo (free, via yfinance) for real runs; Mock for tests."""
import datetime as dt
import time

import numpy as np
import pandas as pd


class YahooProvider:
    name = "Yahoo Finance (yfinance) — prices ~15 min delayed, open interest from prior day"

    def __init__(self):
        import yfinance as yf
        self.yf = yf
        self._tickers = {}

    def _t(self, sym):
        if sym not in self._tickers:
            self._tickers[sym] = self.yf.Ticker(sym)
        return self._tickers[sym]

    def bars(self, symbols, period="1y", chunk=60):
        out = {}
        for i in range(0, len(symbols), chunk):
            batch = symbols[i:i + chunk]
            df = None
            for attempt in range(3):
                try:
                    df = self.yf.download(batch, period=period, interval="1d",
                                          group_by="ticker", auto_adjust=False,
                                          threads=True, progress=False)
                    break
                except Exception as e:  # rate limits, network blips
                    print(f"  download retry {attempt + 1}: {e}")
                    time.sleep(10 * (attempt + 1))
            if df is None or df.empty:
                continue
            for s in batch:
                try:
                    sub = df[s] if isinstance(df.columns, pd.MultiIndex) else df
                    sub = sub.dropna(subset=["Close"])
                    if len(sub):
                        out[s] = sub
                except KeyError:
                    pass
            time.sleep(1)
        missing = [s for s in symbols if s not in out]
        if 0 < len(missing) <= 10:      # Yahoo's bulk download sometimes drops a ticker: try those alone
            time.sleep(2)
            for s in missing:
                try:
                    sub = self.yf.download(s, period=period, interval="1d", auto_adjust=False, progress=False)
                    if isinstance(sub.columns, pd.MultiIndex):
                        sub.columns = sub.columns.get_level_values(0)
                    sub = sub.dropna(subset=["Close"])
                    if len(sub):
                        out[s] = sub
                        print(f"  {s}: recovered on retry")
                except Exception as e:
                    print(f"  {s}: retry failed ({type(e).__name__})")
        return out

    def live_prices(self, symbols):
        """Latest trade incl. pre-market: {sym: (price, iso_time)}."""
        out = {}
        if not symbols:
            return out
        df = self._retry(lambda: self.yf.download(
            symbols, period="2d", interval="5m", prepost=True, group_by="ticker",
            auto_adjust=False, threads=True, progress=False))
        if df is None or df.empty:
            return out
        for s in symbols:
            try:
                sub = df[s] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub.dropna(subset=["Close"])
                if len(sub):
                    out[s] = (float(sub["Close"].iloc[-1]), pd.Timestamp(sub.index[-1]).isoformat())
            except KeyError:
                pass
        return out

    def expirations(self, sym):
        return list(self._retry(lambda: self._t(sym).options) or [])

    def chain(self, sym, expiry):
        oc = self._retry(lambda: self._t(sym).option_chain(expiry))
        if oc is None:
            return None, None
        return oc.calls, oc.puts

    def next_earnings(self, sym, today):
        """Next earnings date on/after today, or None (ETFs have none)."""
        try:
            cal = self._t(sym).calendar
            dates = cal.get("Earnings Date") if isinstance(cal, dict) else None
            for d in sorted(dates or []):
                d = pd.Timestamp(d).date()
                if d >= today:
                    return d
        except Exception:
            pass
        try:
            ed = self._t(sym).get_earnings_dates(limit=8)
            if ed is not None and len(ed):
                fut = sorted(d.date() for d in ed.index if d.date() >= today)
                if fut:
                    return fut[0]
        except Exception:
            pass
        return None

    @staticmethod
    def _retry(fn, tries=3):
        for attempt in range(tries):
            try:
                return fn()
            except Exception as e:
                if attempt == tries - 1:
                    print(f"  giving up: {e}")
                    return None
                time.sleep(3 * (attempt + 1))


class MockProvider:
    """Deterministic fake market for tests and the sample dashboard."""
    name = "SAMPLE DATA (mock provider)"

    def __init__(self, n=400, seed=7):
        self.rng = np.random.default_rng(seed)
        self.symbols = [f"DEMO{i:03d}" for i in range(n)]
        self._bars = {s: self._walk() for s in self.symbols}
        self.today = dt.date.today()

    def _walk(self, days=260):
        r = self.rng
        price0 = r.uniform(8, 400)
        drift = r.normal(0, 0.0015)
        vol = r.uniform(0.008, 0.03)
        # volatility regime changes create squeezes
        regime = np.repeat(r.uniform(0.4, 1.6, days // 20 + 1), 20)[:days]
        rets = r.normal(drift, vol, days) * regime
        close = price0 * np.exp(np.cumsum(rets))
        high = close * (1 + np.abs(r.normal(0, vol / 2, days)))
        low = close * (1 - np.abs(r.normal(0, vol / 2, days)))
        base_v = r.uniform(3e5, 2e7)
        volume = base_v * np.exp(r.normal(0, 0.35, days)) * regime
        idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=days)
        return pd.DataFrame({"Open": close, "High": high, "Low": low,
                             "Close": close, "Volume": volume}, index=idx)

    def bars(self, symbols, **_):
        return {s: self._bars[s] for s in symbols if s in self._bars}

    def live_prices(self, symbols):
        r = np.random.default_rng(11)
        now = pd.Timestamp.now(tz="America/New_York").isoformat()
        return {s: (float(self._bars[s]["Close"].iloc[-1] * (1 + r.normal(0, 0.015))), now)
                for s in symbols if s in self._bars}

    def expirations(self, sym):
        # Fridays over the next ~6 weeks
        d = self.today
        fridays = [d + dt.timedelta(days=(4 - d.weekday()) % 7 + 7 * k) for k in range(6)]
        return [f.isoformat() for f in fridays if f > d]

    def chain(self, sym, expiry):
        px = float(self._bars[sym]["Close"].iloc[-1])
        step = 1 if px < 50 else 2.5 if px < 150 else 5
        atm = round(px / step) * step
        strikes = [atm + step * k for k in range(-6, 7)]
        rng = np.random.default_rng(abs(hash((sym, expiry))) % 2**32)

        def side(is_call):
            rows = []
            for k in strikes:
                intrinsic = max(px - k, 0) if is_call else max(k - px, 0)
                mid = intrinsic + px * 0.02 * np.exp(-abs(k - px) / (px * 0.05))
                spread = mid * rng.uniform(0.02, 0.16)
                rows.append({
                    "contractSymbol": f"{sym}{expiry.replace('-', '')[2:]}{'C' if is_call else 'P'}{int(k * 1000):08d}",
                    "strike": k, "bid": round(mid - spread / 2, 2), "ask": round(mid + spread / 2, 2),
                    "lastPrice": round(mid, 2), "volume": int(rng.integers(0, 5000)),
                    "openInterest": int(rng.integers(50, 8000)),
                    "impliedVolatility": float(rng.uniform(0.25, 0.9)),
                })
            return pd.DataFrame(rows)

        return side(True), side(False)

    def next_earnings(self, sym, today):
        n = int(sym[-3:])
        return None if n % 3 else today + dt.timedelta(days=n % 20 + 2)
