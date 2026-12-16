"""Perps scan settings. Edit, push, and the next run uses them."""

INTERVAL = "1h"            # candle size for the setups
BARS = 300                 # history to load (12.5 days of 1h candles)
MIN_VOLUME_USD = 25_000_000   # 24h notional volume on Hyperliquid
MAX_MARKETS = 40           # most-traded markets that pass the volume filter
ALWAYS = ["BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE", "ADA", "LINK"]   # the 8 Robinhood also lists
MAX_SPREAD_BPS = 5.0       # best bid/ask spread on a hit

INDICATORS = {
    "sma_fast": 20, "sma_slow": 50, "rsi_len": 14, "bb_len": 20, "bb_std": 2.0,
    "bb_rank_lookback": 126, "level_lookback": 20, "vol_short": 5, "vol_long": 20,
    "atr_len": 14,
}

# Distances are in ATRs (average true range of a 1h candle), so they fit BTC and small coins alike.
BREAKOUT = {"max_dist_atr": 1.0, "rsi_min": 55, "rsi_max": 70, "bb_rank_max": 25, "vol_ratio_min": 1.0}
BREAKDOWN = {"max_dist_atr": 1.0, "rsi_min": 30, "rsi_max": 45, "bb_rank_max": 25, "vol_ratio_min": 1.0}
PULLBACK = {"band_atr": 0.5, "rsi_min": 40, "rsi_max": 50, "vol_ratio_max": 1.0}
RALLY = {"band_atr": 0.5, "rsi_min": 50, "rsi_max": 60, "vol_ratio_max": 1.0}

WATCH = {
    "chase_atr": 0.5,       # past the trigger by more than this -> "gapped past"
    "bounce_atr": 0.5,      # pullback / rally trigger sits this far beyond the 20 MA
    "invalid_atr": 1.0,     # pullback / rally invalid this far through the 20 MA
}

OUTPUT_PATH = "docs/data/perps.json"
