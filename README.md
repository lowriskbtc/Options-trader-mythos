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

After that, it scans by itself on weekdays at about 10:30 AM and 2:30 PM ET (11:30 AM and 3:30 PM during daylight time).
GitHub may start scheduled runs a few minutes late. The **Run scan ↗** button on the dashboard opens the workflow, where you can trigger a manual run.

## Tuning

All numbers live in `scanner/config.py`: thresholds, the ticker universe and the contract filters. Edit, commit, and the next run uses them.

## Notes and limits

- Data comes from Yahoo Finance through `yfinance`: free and unofficial, with prices about 15 minutes delayed and open interest from the prior day.
  Run during market hours. Outside them, bid/ask is often 0, so contracts fail the spread check.
- Yahoo sometimes rate-limits cloud servers. If a run gets no data, it fails and keeps the last results. Just re-run it.
- "Tight Bollinger Bands" means today's band width ranks in the lowest 25% of the last ~126 sessions.
  "Pre-breakout" uses the 20-day high **before today**, so a stock that already closed above it doesn't count.
- Before you trade, confirm quotes in Robinhood. Claude with the Robinhood MCP connector can pull live chains for the hits.

## Run locally

```bash
pip install -r requirements.txt
python -m scanner.run          # real data -> docs/data/results.json
python -m scanner.run --mock   # sample data, no network
python -m pytest -q tests
cd docs && python -m http.server   # open http://localhost:8000
```
