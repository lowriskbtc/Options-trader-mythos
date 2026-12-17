"""Perps scan settings. Edit, push, and the next run uses them."""

INTERVAL = "1h"            # candle size for the setups
BARS = 300                 # history to load (12.5 days of 1h candles)
# Loosened on 12/16 to collect paper-trade data; tighten once we know which setups pay.
# The strict values are kept in the comments. Each paper trade records RULES and its entry numbers.
RULES = "loose-1"
MIN_VOLUME_USD = 2_000_000    # 24h notional volume on Hyperliquid (strict: 5M)
MAX_MARKETS = 50           # most-traded markets that pass the volume filter (strict: 40)
ALWAYS = ["BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE", "ADA", "LINK"]   # the 8 Robinhood also lists
MAX_SPREAD_BPS = 8.0       # best bid/ask spread on a hit (strict: 5)

INDICATORS = {
    "sma_fast": 20, "sma_slow": 50, "rsi_len": 14, "bb_len": 20, "bb_std": 2.0,
    "bb_rank_lookback": 126, "level_lookback": 20, "vol_short": 5, "vol_long": 20,
    "atr_len": 14,
}

# Distances are in ATRs (average true range of a 1h candle), so they fit BTC and small coins alike.
# strict: BREAKOUT 1.0 ATR, RSI 55-70, rank 25, vol 1.0 | BREAKDOWN 1.0 ATR, RSI 30-45, rank 25, vol 1.0
#         PULLBACK 0.5 ATR, RSI 40-50, vol < 1.0     | RALLY 0.5 ATR, RSI 50-60, vol < 1.0
BREAKOUT = {"max_dist_atr": 1.5, "rsi_min": 50, "rsi_max": 72, "bb_rank_max": 40, "vol_ratio_min": 0.9}
BREAKDOWN = {"max_dist_atr": 1.5, "rsi_min": 28, "rsi_max": 50, "bb_rank_max": 40, "vol_ratio_min": 0.9}
PULLBACK = {"band_atr": 0.8, "rsi_min": 38, "rsi_max": 55, "vol_ratio_max": 1.2}
RALLY = {"band_atr": 0.8, "rsi_min": 45, "rsi_max": 62, "vol_ratio_max": 1.2}

WATCH = {
    "chase_atr": 0.5,       # past the trigger by more than this -> "gapped past"
    "bounce_atr": 0.5,      # pullback / rally trigger sits this far beyond the 20 MA
    "invalid_atr": 1.0,     # pullback / rally invalid this far through the 20 MA
}

OUTPUT_PATH = "docs/data/perps.json"
