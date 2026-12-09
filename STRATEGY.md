# Strategy note — btc-ledger-trend-bot

## Idea

Follow established trends in ETH, SOL and RAY against BTC, size by
relative strength, and protect the downside first: the score rewards
the BTC kept and punishes the worst drawdown, so the bot is built to
survive the choppy stretches and only press when a trend has proven
itself.

## Rules the bot trades by

- **Entry.** An asset becomes a candidate when its fast EMA (8
  candles) is above its slow EMA (32), the close is above the slow
  EMA, and 32-candle momentum is positive — confirmed on two
  consecutive candles. Nothing is bought on a single candle's move.
- **Sizing.** Candidates share a 90%-of-equity deployment budget in
  proportion to their momentum; one asset is capped at 60% of equity.
  Orders respect the protocol's 20% minimum.
- **Exit.** Sell in full on a trend break (fast EMA under slow EMA),
  a 3% trailing stop from the highest close since entry, or a 3%
  hard stop under the fill price. No partial exits, no averaging down.
- **Circuit breaker.** If portfolio equity falls 6% from its peak,
  everything is sold and the bot sits out 16 candles.
- **Ledger.** The bot mirrors the replay's bookkeeping (cash,
  quantities, fills at the next candle's open, 0.3% fee), so sizes
  are computed from the same equity the replay sees.

## Evidence

On the kit's dev dataset (288 candles), replayed locally with
`backtest.py` under the documented rules: this bot finishes at
**1.051116 BTC with a 4.27% maximum drawdown**, against 1.000000 for
holding and 0.788006 / 21.20% for the kit's momentum baseline.
Split in halves it loses a little in the choppy first half (−1.5%,
2.3% drawdown) and earns in the trending second (+7.0%, 2.4%
drawdown) — the expected trend-follower profile. Parameters sit on
plateaus (neighbouring values score alike) rather than at the
sample's single best point, because the graded replay is a longer,
different window.

## Risks

Trend following gives back gains at trend turns and can bleed small
amounts in flat markets; the stops and the circuit breaker bound
that bleed but cannot remove it. Past behaviour on the dev window is
not a promise about the graded one.
