# Notes on these logs

Read these before using the logs for analysis or training.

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
