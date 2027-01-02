# Notes on these logs

Read these before using the logs for analysis or training.

## 2027-01-02: stock setup rules loosened (loose-1 → loose-2)

From 2027-01-02 the options scanner's setup rules are looser, to get more paper trades. The plan is to tighten
them again if the results turn bad. The `rules` field in `options_signals.jsonl` and each trade's entry facts say
which version a row came from.

| Setting | loose-1 (to 2027-01-01) | loose-2 (from 2027-01-02) |
|---|---|---|
| Breakout / breakdown squeeze (`bb_rank_max`) | lowest 25% of 6 months | lowest 50% |
| Breakout RSI | 55–70 | 50–75 |
| Breakdown RSI | 30–45 | 25–50 |
| Pullback RSI | 40–50 | 35–55 |
| Chase window (`max_chase_pct`) | 2% past the trigger | 3% |

Nothing else changed: the same 479-name list, contract filters and paper-trading rules (+50% target, −35% stop,
exit 2 days before expiry, $500 a trade, 5 positions).

## 2026-12-31: crypto mood filter turned on

From about 11:00 AM ET on 2026-12-31, the crypto paper trader no longer opens a trade when the market mood at entry is
10 or more points against its side: a long when the mood is −10 or lower, a short when it is +10 or higher
(`mood_filter` in `perps/paper.py`). Each skipped trade is still followed on paper under the same rules, with no
effect on cash. Its result goes to `perps_mood_skips.jsonl` (`kind: skipped_trade`) and `mood_skips_closed` in
`perps_paper.json`. Trades from before this include against-mood trades; trades after don't. Use `features.mood` to
tell them apart. `python -m perps.mood_report` compares the real trades with the skipped ones.

## 2026-12-28: stock list expanded from 172 to 479 names

The options scanner's list (`UNIVERSE` in `scanner/config.py`) grew from 172 to 479 tickers at about
11:30 AM ET on 2026-12-28. (484 were added at first; BK, CTRA, FI, MMC and PSTG returned no Yahoo data and were dropped.) The setup rules, contract filters and paper trading rules did not change, so
trades before and after are comparable. Setup counts per day are not: expect roughly two to three times as
many. The stock market mood's breadth and trend parts are measured across the scanned list, so mood scores
before and after this point are on slightly different bases.

## 2026-12-28: stock options, missing quotes and holidays

**Missing quotes.** When Yahoo has no quote for an option, often before the open, it sends a 0 bid and a 0
ask. The paper trader stored those as the position's bid and ask, so the dashboard and Claude's 8:34 AM
check-in on 2026-12-28 saw $0 for the RTX call. Claude held, and nothing was sold, because exits only use
live quotes during market hours. From 2026-12-28 a 0 bid with a 0 ask keeps the last real quote and marks
the position `quote_missing_at`. Claude's facts now carry `quote_time`, `market_open_now` and a
`quote_note` when the quote isn't fresh. Rows in `options_checkins.jsonl` from before this with
`"bid": 0.0, "ask": 0.0` are missing quotes, not prices.

**Holidays.** The stock side treated every weekday as a trading day. On 2026-12-25 (Christmas) it worked from
Dec 24's last quotes: no trade happened, but the weekend log recorded RTX's hold as starting Dec 25.
`options_weekend.jsonl` has a `correction` row (from Dec 24, 4 days), and the position's `weekend_holds` was
fixed the same way. `scanner/calendar.py` now holds the NYSE holidays and 1 PM early closes for 2026 and 2027.
Scheduled scans, paper exits and the "market open" checks all use it.

## 2026-12-23: crypto paper exits corrected (skipped-candle bug)

**What was wrong.** Between runs, the crypto paper trader checks the candles since its last check for a stop,
target or liquidation that was touched. Until 2026-12-23 08:52 UTC it walked 15-minute candles but dropped the
one in progress at each check, so most of every quarter hour went unseen. A level touched mid-candle could be
missed: a trade could close later, at a worse price or for another reason, or not at all. The worst case was
the INIT short of 2026-12-23. Its liquidation price sat inside its stop, and it rallied through it at
08:20 UTC inside a candle the trader skipped. It was then closed at 08:25 because its setup turned invalid
(−$348.24). Liquidated, it is −$528.83.

**The fix.** From 2026-12-23 08:52 UTC the trader walks 1-minute candles from the minute of the last check
(`perps/paper.py`, `manage`). If no candles come back, a mark already past a level closes the position.

**The correction.** `perps/correct.py` (the `correct` workflow) re-walked every trade closed before the fix,
and every position still open that was opened before it. It used 1-minute candles where Hyperliquid still
had them and 5-minute candles otherwise, and applied the first level touched, as if the bug had never
existed. For each changed trade:
- `perps_paper.json`: the trade's exit, time, reason, P&L, fee and funding are the corrected ones, and
  the originals are under `corrected`. Cash moves by the P&L difference. The equity curve moves by it from
  the corrected exit on; between a corrected exit and the old one, the curve is approximate. Old events
  carry `[corrected: …]`.
- `perps_trades.jsonl`: a new row with the corrected values and a `corrected` field. **Use the latest row
  for each `id`.**
- `perps_corrections.jsonl`: one row per changed trade (old and new), and a summary.
- `perps_checkins.jsonl`: a `correction` row for each trade Claude closed early that, corrected, had
  already hit a level. Those closes and their `claude_edge` don't count.
- `perps_mood_exits.jsonl`: corrected `result` rows. A trigger after the corrected exit is `void`.

**Limits.** With 5-minute candles, the candle holding the entry includes up to 5 minutes before it, and
funding is scaled to the corrected time held. `perps_rewalk.json` is the report-only check from before
the correction.

**Also from 2026-12-23: the liquidation check.** New crypto positions lower their leverage until liquidation
sits at least 1.25 stop distances away (`liq_buffer`). A trade where even 1x can't do that is skipped, and an
event says so. Trades from before the check can have a liquidation price inside their stop.

## 2026-12-23: the liquidation check applied to earlier trades

So that the record reads as if the check had always existed, `perps/correct.py` (`liq_check`) re-ran each
earlier crypto trade whose liquidation sat inside 1.25 stop distances, at the leverage the check would have
used. Only one trade qualified: the INIT short. At 2x its liquidation is far past the stop. Re-walked on
1-minute candles, it reached neither before its setup turned invalid at 08:25 UTC, so it closes there at
2x. Size, fees and funding scale with the lower leverage. The trade's values before this step are under
`liq_corrected`, and `perps_corrections.jsonl` has a `liq_check` row and a summary. Cash and the equity curve
move by the difference from the exit on.
