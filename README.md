# Setup Scanner

Scans liquid stocks and ETFs for three short-dated options setups, then picks
7–14 DTE contracts that pass liquidity filters. Runs free on GitHub Actions and
publishes a phone-friendly dashboard on GitHub Pages. **It never places orders.**

| Scan | Side | Rules |
|---|---|---|
| Pre-breakout | Calls | Above 50-day MA · 0–3% below prior 20-day high · Bollinger width in lowest 25% of ~6 months · 5-day avg volume > 20-day · RSI 55–70 |
| Pullback | Calls | Above 50-day MA · close within ±2% of 20-day MA · RSI 40–50 · 5-day avg volume < 20-day |
| Pre-breakdown | Puts | Below 50-day MA · 0–3% above prior 20-day low · tight bands · rising volume · RSI 30–45 |

Every scan also requires price > $10, 20-day average volume > 1M, and weekly options listed.

For each hit: expirations 7–14 days out, the ATM strike plus 1 strike OTM,
open interest > 500, spread < 10% of mid. If earnings fall before expiration, the hit is flagged.

## Set up (about 5 minutes, free)

1. Create a new **public** GitHub repo (for example `setup-scanner`) and upload everything in this folder.
   The free GitHub plan needs a public repo for Pages. No secrets are stored, since Yahoo data needs no key.
2. **Settings → Pages**: Source = *Deploy from a branch*, Branch = `main`, folder = `/docs`. Save.
3. **Settings → Actions → General → Workflow permissions**: choose *Read and write permissions*. Save.
4. **Actions** tab → enable workflows if asked → **scan** → **Run workflow** to do the first scan now.
5. Open `https://<your-username>.github.io/setup-scanner/`. On Android, use Chrome menu → *Add to Home screen*.

## Daily schedule (weekdays, Eastern time)

| Time | Run | What it does |
|---|---|---|
| ~4:20 PM | **After close** | Runs the 3 setups on finished daily candles and builds the next day's watchlist. Contract quotes are as of the close. |
| ~9:05 AM | **Pre-market** | Checks each watchlist stock's pre-market price and gap vs. the close, then sets a status. |
| ~10:05 AM | **After open** | Re-checks status at the current price and pulls live option quotes, so spreads have settled after the open. |
| hourly to ~3:35 PM | **Hourly check** | Updates current prices and statuses and manages paper positions. It doesn't re-run the scans. |

Setups are always judged on **finished candles**. Today's half-formed candle never counts, because it would understate volume and skew RSI.

Status on each card:
- **Ready**: the setup is intact and the level hasn't been hit yet
- **Triggered**: price has gone through the level (20-day high/low, or bouncing off the 20-day MA) by up to 2%
- **Gapped past**: more than 2% through the level, which would mean chasing
- **Invalid**: price lost the 50-day MA, or for pullbacks, dropped well under the 20-day MA

GitHub cron runs in UTC, so each run is scheduled twice to cover both EST and EDT. The scanner skips the copy that lands outside its time window, and it skips repeats of the same run on the same day.
GitHub may start scheduled runs a few minutes late. To run one by hand, use the **Run scan ↗** button on the dashboard, then **Run workflow**. You can pick a mode there, or leave it on *auto*.

## Paper trading (simulated, no real orders)

Turn it on or off from GitHub: **Actions → paper → Run workflow**, then pick `on`, `off` or `reset`. The dashboard's "Turn on / Turn off" button opens that page.

While it's on, the scanner does the following:
- **Buys** when a setup's status turns *Triggered* during market hours. It takes the liquid 7–14 DTE contract with the tightest spread and fills at the **ask**. Each trade costs up to $500, with at most 5 positions open, one per ticker. It skips setups with earnings before expiration and doesn't re-buy a ticker within 3 days of selling it.
- **Checks** open positions on every run during market hours (~10 AM, then hourly until ~3:35 PM ET), marking them at the mid.
- **Sells** at the **bid** in four cases: +50% (target), −35% (stop), 2 days before expiration, or when its setup turns *Invalid*. A position that expires without being sold settles at its intrinsic value.
- **Logs** every fill, exit, the account value over time and the P&L to `docs/data/paper.json`, which the dashboard shows.

Turning it **off** stops new trades. Positions that are already open keep being checked until they close. **Reset** clears the account back to $10,000.

To change any of these rules, edit `paper_settings.json` (starting cash, cost per trade, number of positions, target, stop, days-before-expiry exit, statuses that trigger a buy).

The results are only as good as Yahoo's quotes: they are delayed about 15 minutes, and its bids and asks can be stale or zero. Real fills would differ.

## Setup reads

Every setup gets a short plain-English read on the dashboard: where price sits against its trigger, what would trigger it or cancel it, and whether its contracts are liquid enough to trade. Paper trades save the read from the moment they were bought.

- **Built in (free):** the scanner writes the reads from the numbers on every run.
- **Written by Claude (optional):** add a repository secret named `ANTHROPIC_API_KEY` (**Settings → Secrets and variables → Actions → New repository secret**) holding an API key from console.anthropic.com. Each run then sends the setups' numbers to Claude (`claude-haiku-5-5`, about a fraction of a cent per run), and the cards say "Claude's read". If the call fails, the scanner falls back to the built-in reads. The reads describe the setup and never recommend a trade.

## Tuning

All numbers live in `scanner/config.py`: thresholds, the ticker universe and the contract filters. Edit, commit, and the next run uses them.

## Notes and limits

- Data comes from Yahoo Finance through `yfinance`: free and unofficial, with prices about 15 minutes delayed and open interest from the prior day.
  Bid/ask is often 0 outside market hours, so contracts can fail the spread check in the close and pre-market runs. The 10 AM run is the one to trust for spreads.
- Yahoo sometimes rate-limits cloud servers. If a run gets no data, it fails and keeps the last results. Just re-run it.
- "Tight Bollinger Bands" means today's band width ranks in the lowest 25% of the last ~126 sessions.
  "Pre-breakout" uses the 20-day high **before today**, so a stock that already closed above it doesn't count.
- Before you trade, confirm quotes in Robinhood. Claude with the Robinhood MCP connector can pull live chains for the hits.

## Run locally

```bash
pip install -r requirements.txt
python -m scanner.run                 # real data, mode from the clock
python -m scanner.run --mode close    # or premarket / open
python -m scanner.run --mock --mode open   # sample data, no network
python -m pytest -q tests
cd docs && python -m http.server   # open http://localhost:8000
```
