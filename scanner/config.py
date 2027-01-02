"""All scan settings live here. Edit numbers, push, and the next run uses them."""

# Liquid names that usually list weekly options. Weekly availability is
# re-checked at scan time, so a name without weeklies is skipped automatically.
UNIVERSE = [
    # ETFs
    "SPY", "QQQ", "IWM", "DIA", "XLF", "XLE", "XLK", "XLV", "XLI", "XLY", "XLP",
    "XLU", "XLB", "XLC", "XBI", "SMH", "SOXX", "GLD", "SLV", "TLT", "HYG", "EEM",
    "EFA", "FXI", "KWEB", "ARKK", "GDX", "GDXJ", "USO", "UNG", "KRE", "XRT", "IBIT",
    # Mega / large cap tech
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "NFLX",
    "ADBE", "CRM", "ORCL", "INTC", "QCOM", "MU", "AMAT", "LRCX", "KLAC", "TXN",
    "ARM", "SMCI", "MRVL", "ON", "TSM", "ASML", "DELL", "IBM", "CSCO", "NOW",
    "INTU", "ANET", "APP", "VRT",
    # Software / internet / growth
    "PLTR", "SNOW", "CRWD", "PANW", "NET", "DDOG", "ZS", "SHOP", "UBER", "LYFT",
    "ABNB", "DASH", "COIN", "HOOD", "MSTR", "XYZ", "PYPL", "SOFI", "AFRM", "UPST",
    "RBLX", "PINS", "ROKU", "SPOT", "DKNG", "TTD", "PATH", "IONQ", "RGTI", "SOUN",
    "MARA", "RIOT", "CVNA", "ETSY", "WDAY",
    # China ADRs
    "BABA", "JD", "PDD", "BIDU",
    # Financials
    "V", "MA", "JPM", "BAC", "C", "WFC", "GS", "MS", "SCHW", "AXP", "BLK",
    # Consumer
    "KO", "PEP", "MCD", "SBUX", "NKE", "DIS", "WMT", "COST", "TGT", "HD", "LOW",
    "LULU", "CMG", "CCL", "DAL", "UAL", "F", "GM", "RIVN",
    # Industrials / energy
    "BA", "CAT", "DE", "GE", "GEV", "LMT", "RTX", "UPS", "FDX", "XOM", "CVX",
    "OXY", "COP", "SLB", "HAL", "DVN", "CEG", "VST", "OKLO", "NEE",
    # Healthcare
    "PFE", "MRK", "JNJ", "LLY", "ABBV", "UNH", "CVS", "BMY", "AMGN", "GILD",
    "MRNA", "HIMS",
    # Telecom / media
    "T", "VZ", "TMUS", "CMCSA",
    # --- Added 2026-12-28 (479 names in all; BK, CTRA, FI, MMC and PSTG were dropped because Yahoo has no data under those symbols). Same rules; the price and volume filters below still apply.
    # More ETFs
    "XOP", "XME", "XHB", "ITB", "IYR", "VNQ", "XLRE", "IGV", "TAN", "LIT", "URA", "JETS", "EWZ", "EWJ",
    "INDA", "MCHI", "ASHR", "KBE", "IEF", "LQD", "JNK", "ETHA", "TQQQ", "SQQQ", "SOXL", "UVXY",
    # Semis / hardware
    "ADI", "MCHP", "NXPI", "MPWR", "WDC", "STX", "HPQ", "HPE", "QRVO", "SWKS", "TER", "ENTG", "APH",
    "GLW", "KEYS", "COHR", "LITE", "CIEN", "NTAP", "ALAB", "CRDO", "GFS", "FSLR", "ENPH",
    # Software / internet
    "SNPS", "CDNS", "ADSK", "TEAM", "HUBS", "MDB", "OKTA", "TWLO", "DOCU", "ZM", "U", "AI", "GTLB",
    "ESTC", "FTNT", "CHKP", "AKAM", "ACN", "FIS", "GPN", "MELI", "SE", "NU", "GRAB", "CPNG",
    "TOST", "BILL", "RDDT", "DUOL", "CHWY", "W", "EBAY", "CART", "SNAP", "EA", "TTWO", "CRWV", "NBIS",
    # Crypto miners and companies
    "CLSK", "CIFR", "IREN", "WULF", "HUT", "CORZ", "BTDR", "GLXY", "CRCL",
    # China ADRs
    "NIO", "XPEV", "LI", "BILI", "TME", "NTES", "BEKE", "FUTU", "TCOM", "YUMC", "ZTO",
    # Financials
    "USB", "PNC", "TFC", "COF", "ALLY", "KKR", "BX", "APO", "ARES", "ICE", "CME", "SPGI", "MCO",
    "MET", "PRU", "AIG", "CB", "PGR", "TRV", "STT", "NDAQ", "IBKR", "BRK-B",
    # Consumer
    "BKNG", "MAR", "HLT", "RCL", "NCLH", "LVS", "WYNN", "MGM", "CZR", "YUM", "DPZ", "DRI", "CAVA",
    "WING", "TJX", "ROST", "DG", "DLTR", "BBY", "ULTA", "EL", "PG", "CL", "KMB", "MDLZ", "HSY",
    "GIS", "KHC", "MO", "PM", "STZ", "KDP", "MNST", "CELH", "ELF", "DECK", "CROX", "ONON", "TPR",
    "ANF", "ORLY", "AZO", "TSCO", "KR", "SYY", "ADM", "TSN", "LCID", "TM", "STLA",
    # Industrials / aerospace / transport
    "HON", "MMM", "EMR", "ETN", "PH", "ITW", "URI", "PCAR", "NOC", "GD", "LHX", "HWM", "TDG",
    "AXON", "JCI", "CARR", "OTIS", "WM", "RSG", "CSX", "UNP", "NSC", "ODFL", "AAL", "LUV", "ALK",
    "JBLU", "ACHR", "JOBY", "RKLB", "ASTS", "PWR", "EME",
    # Energy / materials
    "EOG", "MPC", "VLO", "PSX", "KMI", "WMB", "OKE", "ET", "EPD", "LNG", "BKR", "FANG", "APA",
    "EQT", "AR", "RRC", "CCJ", "UEC", "LEU", "SMR", "NUE", "STLD", "CLF", "AA", "FCX",
    "NEM", "SCCO", "MP", "ALB", "LIN", "APD", "DOW", "LYB", "DD", "MOS", "CF", "NTR",
    # Utilities / real estate
    "DUK", "SO", "D", "AEP", "EXC", "SRE", "PCG", "NRG", "TLN", "AMT", "PLD", "CCI", "EQIX", "O",
    "SPG", "DLR", "VICI",
    # Healthcare
    "TMO", "DHR", "ABT", "ISRG", "SYK", "BSX", "MDT", "EW", "ZTS", "VRTX", "REGN", "BIIB", "ELV",
    "CI", "HUM", "CNC", "MCK", "COR", "HCA", "DXCM", "IDXX", "ALGN", "PODD", "NVO", "AZN", "GSK",
    "SNY", "TEVA", "VKTX", "BNTX", "CRSP", "ILMN", "IQV", "BDX",
    # Media / entertainment
    "CHTR", "WBD", "FOXA", "LYV", "SIRI",
]

# Base filters (every scan)
BASE = {
    "min_price": 10.0,
    "min_avg_volume": 1_000_000,   # average shares/day
    "avg_volume_days": 20,
}

# Indicator settings
INDICATORS = {
    "sma_fast": 20,
    "sma_slow": 50,
    "rsi_len": 14,
    "bb_len": 20,
    "bb_std": 2.0,
    # "Tight" Bollinger Bands = today's band width is in the lowest X% of the
    # last N sessions (a squeeze).
    "bb_rank_lookback": 126,       # ~6 months
    "level_lookback": 20,          # 20-day high / low
    "vol_short": 5,                # recent volume window
    "vol_long": 20,                # baseline volume window
}

# Pre-breakout (calls)
BREAKOUT = {
    "max_dist_pct": 3.0,     # close is 0-3% below the prior 20-day high
    "rsi_min": 50, "rsi_max": 75,   # loose-1 (to 2027-01-02): 55-70
    "bb_rank_max": 50,       # band width in lowest 50% of last ~6 months; loose-1: 25
    "vol_ratio_min": 1.0,    # 5-day avg volume > 20-day avg volume
}

# Pullback (calls)
PULLBACK = {
    "sma20_band_pct": 2.0,   # close within +/-2% of the 20-day MA
    "rsi_min": 35, "rsi_max": 55,   # loose-1: 40-50
    "vol_ratio_max": 1.0,    # 5-day avg volume < 20-day avg volume
}

# Pre-breakdown (puts) - mirror of breakout
BREAKDOWN = {
    "max_dist_pct": 3.0,     # close is 0-3% above the prior 20-day low
    "rsi_min": 25, "rsi_max": 50,   # loose-1: 30-45
    "bb_rank_max": 50,              # loose-1: 25
    "vol_ratio_min": 1.0,
}

# Contract selection for every hit
# Loosened on 12/17 to collect paper-trade data: Yahoo's delayed option quotes run wide, and almost
# nothing passed. Paper trades still buy at the ask and sell at the bid, so wide spreads cost what
# they would. Every trade records RULES and its entry numbers so these can be tightened from results.
RULES = "loose-2"           # from 2027-01-02: looser squeeze, RSI bands and chase window (see docs/data/logs/NOTES.md)
CONTRACTS = {
    "dte_min": 7, "dte_max": 14,
    "strikes_out": 1,        # ATM strike plus this many strikes OTM
    "min_open_interest": 100,   # strict: 500
    "max_spread_pct": 25.0,     # (ask - bid) / mid; strict: 10
    # "Has weekly options" = at least this many expirations within the next
    # `weekly_window_days` calendar days.
    "weekly_min_expirations": 2,
    "weekly_window_days": 15,
}

# Run modes (times are US Eastern). The schedule fires a few times a day and
# each run picks its mode from the clock:
#   close     – after 4:05 PM: setups on finished candles -> tomorrow's watchlist
#   premarket – 8:45-9:30 AM: gap check on the watchlist vs. last close
#   open      – 9:45 AM-4 PM: status at current price + live option quotes
MODE_WINDOWS = {
    "premarket": ("08:45", "09:30"),
    "open": ("09:45", "16:00"),
    "close": ("16:05", "23:59"),
}

# Status rules for the watchlist once price moves
WATCH = {
    # Past the trigger level by more than this -> "gapped past" (chasing)
    "max_chase_pct": 3.0,       # loose-1: 2.0
}

OUTPUT_PATH = "docs/data/results.json"
