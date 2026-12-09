# btc-ledger-trend-bot

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/dyth-5/btc-ledger-trend-bot/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/dyth-5/btc-ledger-trend-bot/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A trend-following trading bot for the make.fun **BTC Ledger** bounty: it trades ETH, SOL and RAY against BTC on 15-minute candles, starting from 1.0 BTC of paper money, and is scored on the BTC it finishes with and on how shallow its worst drawdown stays.

## The strategy

1. **Trade only established trends.** An asset is a candidate when its fast EMA (8 candles) sits above its slow EMA (32), the close is above the slow EMA, and its 32-candle momentum is positive -- confirmed on two consecutive candles before any buy.
2. **Back the strongest trend.** Position size follows relative momentum across the three assets: up to 90% of equity deployed in total, at most 60% in a single asset, always respecting the protocol's 20% minimum order size.
3. **Leave decisively.** A position is sold in full when its trend breaks (fast EMA under slow EMA), when the close falls 3% under the highest close since entry (trailing stop), or 3% under the fill price (hard stop). A portfolio circuit breaker flattens everything and pauses trading if equity draws down 6% from its peak.
4. **Keep an exact ledger.** The bot mirrors the replay's own bookkeeping -- cash, quantities, pending orders that fill at the next candle's open, the 0.3% fee -- so every size is computed from the same equity the replay sees. With a 0.3% fee per trade, the bot trades rarely and on purpose.

## Backtest (dev dataset, 288 candles)

Rebuilt with `backtest.py` in this repository, which replays the kit's dev candles under the documented rules (fills at the next open, 0.3% fee, equity marked at each close):

| Bot | Final BTC | Max drawdown |
| --- | --- | --- |
| Hold (never trade) | 1.000000 | 0.00% |
| Kit momentum baseline | 0.788006 | 21.20% |
| **This bot** | **1.051116** | **4.27%** |

The graded replay runs on a longer, separately recorded window, so parameters were chosen on plateaus (neighbouring settings score alike), not on the single best point of this sample: the bot loses a little in the choppy first half of the dev set (-1.5%, drawdown 2.3%) and earns in the trending second half (+7.0%, drawdown 2.4%), which is the expected profile of a trend follower.

## Run it

The grader runs the bot as `python3 -P -s /bot/main.py`. It speaks the `agent-fun/btc-ledger/v1` protocol: one JSON candle per line on stdin, exactly one JSON decision per line on stdout.

```sh
python3 backtest.py main.py   # replay the dev dataset through the bot
```

Python 3 standard library only. Parameters live at the top of `main.py` and accept `BL_*` environment overrides for backtest sweeps; a graded run sets none.

---
<sub>Entered on [make.fun](https://make.fun/?ref=htmxv7cc&utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
