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
open interest of at least 100 and a spread under 25% of mid (loosened from 500 and 10% to collect paper-trade data; the strict values are in comments in `scanner/config.py`, and each paper trade saves its rules version, spread, open interest, IV and setup numbers). If earnings fall before expiration, the hit is flagged.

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
| 8:45–9:30 AM | **Pre-market** | Checks each watchlist stock's pre-market price and gap vs. the close, then sets a status. |
| 9:45 AM | **After open** | Re-runs the setups on finished candles and pulls live option quotes. |
| every 15 min to 4 PM | **Price check** | Updates prices, statuses and option quotes, and manages paper positions. It doesn't re-run the scans. |
| after 4:05 PM | **After close** | Runs the 3 setups on finished daily candles and builds the next day's watchlist. |

**What starts the runs:** GitHub's own schedule is unreliable, so an outside timer (cron-job.org) starts the perps workflow every 15 minutes, and each perps run starts the stock scan on weekdays from 8:40 AM to 6 PM Eastern. The stock scan's `scheduled` mode works out which of the runs above is due and skips repeats. GitHub's cron stays on as a backup.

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
- **Checks** open positions on every run during market hours (every 15 minutes from 9:45 AM to 4 PM ET), marking them at the mid.
- **Sells** at the **bid** in four cases: +50% (target), −35% (stop), 2 days before expiration, or when its setup turns *Invalid*. A position that expires without being sold settles at its intrinsic value.
- **Logs** every fill, exit, the account value over time and the P&L to `docs/data/paper.json`, which the dashboard shows.

Turning it **off** stops new trades. Positions that are already open keep being checked until they close. **Reset** clears the account back to $10,000.

To change any of these rules, edit `paper_settings.json` (starting cash, cost per trade, number of positions, target, stop, days-before-expiry exit, statuses that trigger a buy).

The results are only as good as Yahoo's quotes: they are delayed about 15 minutes, and its bids and asks can be stale or zero. Real fills would differ.

## Crypto perps (Hyperliquid)

The dashboard's **Crypto perps** tab runs the same idea on Hyperliquid perpetuals. Every 15 minutes, around the clock, it scans 1-hour candles.

- **Markets:** perps with over $2M traded in the last 24 hours (up to 50), plus BTC, ETH, SOL, HYPE, XRP, DOGE, ADA and LINK, the 8 that Robinhood also lists.
- **Setups:**
  - Breakout (long): above the 50-hour MA, within 1.5 ATR under the 20-hour high, bands in the lowest 40% of their range, volume steady or rising, RSI 50–72.
  - Pullback (long): uptrend, within 0.8 ATR of the 20-hour MA, RSI 38–55, volume not surging.
  - Breakdown (short): the mirror of Breakout, with RSI 28–50.
  - Failed rally (short): downtrend, within 0.8 ATR of the 20-hour MA, RSI 45–62, volume not surging.
  - These are the loosened "loose-1" rules, set to collect paper-trade data. The stricter originals are in comments in `perps/config.py`. (The stock options scanner is on its own "loose-2" rules since 2027-01-02; see `scanner/config.py` and `docs/data/logs/NOTES.md`.) and every paper trade saves its rules version and entry numbers (RSI, ATR, band rank, volume, funding, market mood) so the rules can be tightened from results.
- **Distances in ATRs:** distances are measured in ATRs (a typical hour's range), so the same rule fits BTC and a $0.40 coin.
- **Live data:** Hyperliquid's public API is live (no 15-minute delay) and needs no key or wallet.
- **Market mood:** a panel at the top of the tab scores the whole market from −100 (risk-off) to +100 (risk-on), as the average of four parts: how many perps are up in 24 hours (every perp with over $1M traded), how many scanned markets sit above their 50-hour MA, where BTC sits against its 20- and 50-hour MAs, and open-interest-weighted funding. It keeps a 24-hour history and shows BTC, ETH, open interest and the daily Crypto Fear & Greed Index (alternative.me, free). It describes the market; it isn't a trade signal. Settings are in `perps/sentiment.py`.
- **Stock market mood:** the Options tab has its own panel on the same −100 to +100 scale, averaging four parts: how many scanned stocks rose in the last finished session, how many sit above their 50-day MA, where SPY and QQQ sit against their 20- and 50-day MAs, and the VIX (13 or lower counts as calm, 28 or higher as fearful, plus whether it is under its 20-day MA). Full scans work out all four; the 15-minute price checks refresh SPY, QQQ and the VIX at current prices and keep breadth from the last full scan. It is logged with every options setup and paper trade (`mood`, `mood_label`, `mood_parts`, `spy_change_pct`, `vix`) to test whether trades taken against the mood do worse. It is not a trade filter yet. Settings are in `scanner/sentiment.py`.
- **Paper trading:** off by default. Turn it on with **Actions → paper → Run workflow**, choose account `perps`, then `on`.
  - **Entries:** each trade uses $500 of margin at 3× (capped by the market's maximum leverage). Up to 4 positions are open at once. Fills are at Hyperliquid's impact price plus the 4.5 bps taker fee.
  - **Exits:** the stop is 1.5 ATR from entry and the target 3 ATR. On every run it walks the 15-minute candles since the last check, so a stop or target touched between runs is caught. When one candle touches both, the stop counts first. A liquidation counts if it comes before the stop.
  - **Funding** is charged on every run: longs pay positive funding, shorts receive it.
  - **Other exits:** a position closes after 48 hours, or when its setup turns invalid.
  - **Settings:** change any of these in `perps_settings.json`. Scan settings are in `perps/config.py`.

The indicator and order-book math comes from [hyperliquid-pro](https://github.com/lowriskbtc/hyperliquid-pro). Its live scalper keeps running on your own machine. This scanner never holds a key and never places an order.

## Setup reads

Every setup gets a short plain-English read on the dashboard: where price sits against its trigger, what would trigger it or cancel it, and whether its contracts are liquid enough to trade. Paper trades save the read from the moment they were bought.

- **Built in (free):** the scanner writes the reads from the numbers on every run.
- **Claude's read, on request:** scans never call Claude; every card gets the free built-in read. Tap **Ask Claude** on the dashboard (it opens the `ask-claude` workflow; tap **Run workflow**) to have Claude (`claude-haiku-5-5`) read the current setups: one API call per market. It needs a repository secret named `ANTHROPIC_API_KEY` (**Settings → Secrets and variables → Actions**). The reads are saved in `docs/data/claude_reads.json`, and the dashboard, the widget and paper trading show each one while its setup keeps the same status and the read is fresh (24 hours for options, 6 for perps). The reads describe the setup and never recommend a trade.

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

## Research logs (for tuning and ML)

Every run appends to JSON Lines files in `docs/data/logs/` (one JSON object per line; they only grow, and the site publishes them). Load one with `pandas.read_json(url, lines=True)`.

| File | One row per | What's in it |
| --- | --- | --- |
| `perps_trades.jsonl`, `options_trades.jsonl` | closed paper trade | entry and exit prices and times, hold time, stop/target, size, entry fee, exit fee, funding (perps), gross and net P&L, R multiple (perps), best and worst price while open, exit reason, the rules version, and every number the setup was entered on |
| `perps_signals.jsonl`, `options_signals.jsonl` | setup first seen, and each status change (ready, triggered, gapped, invalid) | the setup's numbers at that moment (RSI, ATR, band squeeze, volume, distances to the averages and the 20-bar high and low, funding, open interest, spread, market mood; for options the best contract's quote), and whether paper trading entered |
| `perps_labels.jsonl`, `options_labels.jsonl` | signal, once enough time has passed | what price did next, in the setup's direction: returns after 4/12/24/48 hours (perps, also in ATRs) or 1/3/5/10 trading days (options), the best and worst move, and for perps whether +3 ATR or −1.5 ATR came first |

Join signals to labels on `sid`. The signal log covers every setup, not just the ones traded, so a model trained on it doesn't only learn from the trades the current rules happened to take.

**Costs in the paper results:** perps pay Hyperliquid's 4.5 bps taker fee on entry and exit, enter at the impact price (the real cost of a market order through the book), pay or receive hourly funding, and exit stops and targets 5 bps worse than the level (at the candle's open when it gapped through the stop). Options buy at the ask, sell at the bid, and pay $0.03 a contract each way.

## Claude check-in on open paper positions

Claude reviews every open paper position and decides **hold** (let the stop, target, time limit and setup-broke exit handle it) or **close early**. It sees the current P&L, the best and worst so far, the distance to the stop and target, the time left, whether the setup still holds, funding and the market mood. A "close" it is at least 70% sure of closes the paper position at a real exit price (options: the bid, in market hours only; perps: the impact price). Its latest call shows on each position.

- **On its own:** while positions are open, options at 11:30 AM and 3:15 PM ET, perps every 4 hours. One API call (`claude-sonnet-5-5`, change with `CHECKIN_MODEL`) per check-in, so a few a day.
- **On request:** **Ask Claude to check now** on the dashboard, or **Actions → claude-checkin → Run workflow**.
- **Settings:** `claude_checkin` in `paper_settings.json` / `perps_settings.json`: `auto`, `act` (false = advice only), `min_confidence`, `times` (options), `every_hours` (perps).
- **Is it helping?** Each position Claude closes keeps running as a "shadow" under the normal rules. When the shadow exits, `docs/data/logs/options_checkins.jsonl` or `perps_checkins.jsonl` gets a `shadow_outcome` row with `claude_edge`: the early exit's P&L minus what holding would have made. Every decision is in the same file.

### Fix on 2026-12-23: candles between runs

The crypto paper trader looks for stops, targets and liquidations touched between runs. Until 2026-12-23 it walked 15-minute candles but dropped the one in progress at each check, so most of every quarter hour went unseen. It now walks 1-minute candles from the minute of the last check. If no candles come back, it falls back to the current mark: a mark already past a level closes the position. Trades before the fix can be re-checked against 5-minute candles with the `rewalk` workflow (`perps/rewalk.py`), which writes `docs/data/logs/perps_rewalk.json` and changes nothing.

### Liquidation check (crypto)

A trade's stop must come before its liquidation. Each new position uses the highest leverage, up to the setting and the market's maximum, at which liquidation sits at least `liq_buffer` (1.25) stop distances from entry. A very volatile coin can get 2x or 1x, and the label says so (for example `INIT short 2x`). If even 1x can't do that, the trade is skipped with an event. This came after the INIT short of 2026-12-23, whose 1.5 ATR stop sat beyond its 3x liquidation.

### Correction of 2026-12-23

The crypto paper account was corrected for the skipped-candle bug. Trades closed before the fix were re-walked against 1- and 5-minute candles and given the first level touched (`perps/correct.py`, the `correct` workflow). **`docs/data/logs/NOTES.md` says what changed and how to read the logs since.**

### Shadow mood exits (crypto, test only)

Checks whether getting out when the market turns would beat the normal stop and target rules. It never closes anything. On every run, for each open crypto position, it measures how far the market mood (−100 to +100) has moved against the position since entry: a fall for a long, a rise for a short. The first time that reaches 20, 30 and then 45 points, `docs/data/logs/perps_mood_exits.jsonl` gets a `trigger` row with what a market exit right then would have made after fees and funding (`pnl_if_closed`). When the real trade closes, a `result` row puts it beside the real outcome: `mood_edge` = `pnl_if_closed` − `final_pnl`. A positive edge means the mood exit would have done better. The swings are set in `mood_exit_shadow` in `perps/paper.py`, and each trade row in `perps_trades.jsonl` carries its `mood_exits`.
