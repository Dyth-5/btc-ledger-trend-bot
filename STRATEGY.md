# Strategy note — btc-ledger-trend-bot (v2, rebuilt after the live board)

## What went wrong with v1

The first version of this bot scored well on the kit's dev dataset
(1.051116 BTC, 4.27% maximum drawdown) but finished near the bottom
of the live board (#6,141 of 6,332). Diagnosis, confirmed by replaying
the v1 rules across synthetic markets it had never seen: it traded
too eagerly in markets without a trend. In downtrends, choppy
sideways markets and random walks it bled 3–6% through repeated false
entries, while a do-nothing entry keeps exactly 1.0 BTC. The dev
window simply contained more trend than the graded one.

## The v2 idea

Capital first, trend second. The bot may only trade when a trend is
proven several independent ways at once, it starts every position at
the smallest size the protocol allows, and it only presses a
position that is already winning. In markets without a proven trend
it is designed to sit in BTC and finish near 1.0.

## Rules the bot trades by

- **Entry — all must hold, confirmed on 3 consecutive candles:**
  fast EMA (8) above slow EMA (32); close above the slow EMA; the
  slow EMA itself rising over the last 16 candles; 48-candle
  momentum above +1%; EMA separation at least 0.2%; and recent
  per-candle movement calm (mean |move| over 32 candles below
  0.85%) — the last test keeps the bot out of high-volatility chop.
- **Sizing.** First step is the protocol minimum (20% of equity).
  A position earns one more 20% step only after it is up at least
  2% from its fill price with the trend still confirmed; one asset
  is capped at 40% of equity, total deployment at 60%.
- **Exit.** Sell in full on a trend break (fast EMA under slow
  EMA), a 3% trailing stop from the highest close since entry, or a
  3% hard stop under the fill price. An exited asset sits out 24
  candles before it can be bought again — no immediate re-entries.
- **Circuit breaker.** If portfolio equity falls 4% from its peak,
  everything is sold and the bot sits out; every further trip
  multiplies the sit-out by four. Once equity has been 5% up, the
  breaker level never drops below 1.0, so a winning run cannot be
  handed back below break-even.
- **Ledger.** The bot mirrors the replay's bookkeeping (cash,
  quantities, fills at the next candle's open, 0.3% fee), so sizes
  are computed from the same equity the replay sees.

## Evidence

Stress-tested with a multi-regime harness (`robust.py`, kept with
the author's tooling): 10 synthetic 659-step markets — strong and
weak uptrends, downtrend, quiet and choppy sideways, crash-recovery,
pump-and-dump, mixed, random walk, trending-with-pullbacks —
re-randomised on every run. Across repeated batches the v2 bot's
worst final equity was ≈0.96 BTC (v1: ≈0.93), its worst drawdown
≈4.5% (v1: ≈6.9%), its median finish 1.07–1.24, and it still
captures strong trends (best finishes 2.3–2.8 BTC). On the kit's dev
dataset it finishes at 1.0502 BTC with a 1.90% maximum drawdown —
slightly less profit than v1 there, in exchange for a much higher
floor everywhere else.

## Risks

No long-only strategy finishes above 1.0 in every market; v2 bounds
the bad cases instead of eliminating them, and gives up some upside
in the best ones. That trade is deliberate: on a board of thousands
of entries, surviving the wrong regime matters more than squeezing
the right one.
