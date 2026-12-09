#!/usr/bin/env python3
"""BTC Ledger bot: trend-following with a full internal ledger.

Strategy in one paragraph: for each asset (ETH, SOL, RAY, all quoted in
BTC) follow the trend only when it is established -- the fast EMA above
the slow EMA and the close above the slow EMA, confirmed on two
consecutive candles -- and size positions by relative momentum across
the three assets, so the strongest trend carries the most weight. Exit
a position in full when its trend breaks or a trailing stop is hit,
and stop trading for a while if the whole portfolio draws down too
far. Every trade pays 0.3%, so the bot trades rarely and decisively
instead of chasing single candles.

The bot mirrors the replay's ledger exactly: it tracks cash, position
quantities and pending orders (an order fills at the asset's next
candle open, and only when that candle is the very next step), so its
position sizes are computed from the same equity the replay sees.

Protocol (agent-fun/btc-ledger/v1): one JSON candle per line on stdin,
exactly one JSON decision per line on stdout, flushed at once.
Prices are integer decimal strings in pBTC (1e-12 BTC).
"""

import json
import os
import sys

STEP_MS = 15 * 60_000
FEE = 0.003
ASSETS = ("ETH", "SOL", "RAY")


def _param(name, default):
    try:
        return type(default)(os.environ[name])
    except (KeyError, ValueError):
        return default


# Parameters carry environment overrides so the dev backtest can sweep
# them; the graded run sets none and uses these defaults.
EMA_FAST = _param("BL_EMA_FAST", 8)
EMA_SLOW = _param("BL_EMA_SLOW", 32)
MOMENTUM_LOOKBACK = _param("BL_MOMENTUM_LOOKBACK", 32)
CONFIRM_CANDLES = _param("BL_CONFIRM_CANDLES", 2)
TARGET_INVESTED = _param("BL_TARGET_INVESTED", 0.90)   # share of equity deployed across trending assets
MAX_PER_ASSET = _param("BL_MAX_PER_ASSET", 0.60)       # cap for one asset, share of equity
MIN_BUY_PCT = 20            # protocol minimum order size, % of total holdings
TRAIL_STOP = _param("BL_TRAIL_STOP", 0.97)    # sell if close < this share of the highest close since entry
HARD_STOP = _param("BL_HARD_STOP", 0.97)      # sell if close < this share of the fill price
EXIT_ON_FAST_CROSS = _param("BL_EXIT_ON_FAST_CROSS", 0)  # also exit when the close falls under the fast EMA (off: it whipsaws)
MIN_SEPARATION = _param("BL_MIN_SEPARATION", 0.0)        # minimum EMA separation to call it a trend
DD_LIMIT = _param("BL_DD_LIMIT", 0.06)        # portfolio drawdown that triggers the breaker
DD_COOLDOWN = _param("BL_DD_COOLDOWN", 16)     # candles to sit out after the breaker trips


class Asset:
    def __init__(self):
        self.closes = []          # close prices in BTC (float)
        self.ema_fast = None
        self.ema_slow = None
        self.qty = 0.0            # units held (assumed, mirrors the replay)
        self.pending = None       # (side, pct, decided_t)
        self.entry_price = None   # fill price of the current position
        self.high_since_entry = None
        self.up_streak = 0        # consecutive candles with an uptrend signal


class Bot:
    def __init__(self):
        self.cash = 1.0
        self.assets = {a: Asset() for a in ASSETS}
        self.last_close = {}
        self.peak_equity = 1.0
        self.cooldown = 0

    def equity(self):
        total = self.cash
        for name, a in self.assets.items():
            if a.qty > 0 and name in self.last_close:
                total += a.qty * self.last_close[name]
        return total

    def settle_pending(self, name, t, open_price):
        """Apply a pending order if this candle is the very next step."""
        a = self.assets[name]
        if a.pending is None:
            return
        side, pct, decided_t = a.pending
        a.pending = None
        if t != decided_t + STEP_MS:
            return  # no candle at the next step: the replay rejected it
        if side == "buy":
            spend = min(self.cash, self.equity() * pct / 100)
            qty = spend * (1 - FEE) / open_price
            if qty > 0:
                if a.qty == 0:
                    a.entry_price = open_price
                    a.high_since_entry = open_price
                else:
                    a.entry_price = (a.entry_price * a.qty + open_price * qty) / (a.qty + qty)
                a.qty += qty
                self.cash -= spend
        else:
            qty = a.qty * pct / 100
            if qty > 0:
                self.cash += qty * open_price * (1 - FEE)
                a.qty -= qty
                if a.qty <= 1e-15:
                    a.qty = 0.0
                    a.entry_price = None
                    a.high_since_entry = None

    def momentum(self, a):
        if len(a.closes) <= MOMENTUM_LOOKBACK:
            return 0.0
        return a.closes[-1] / a.closes[-1 - MOMENTUM_LOOKBACK] - 1

    def decide(self, candle):
        try:
            asset = candle["asset"]
            t = candle["t"]
            open_p = int(candle["open"]) / 1e12
            close_p = int(candle["close"]) / 1e12
        except (KeyError, TypeError, ValueError):
            return {"action": "hold"}
        if asset not in self.assets or open_p <= 0 or close_p <= 0:
            return {"action": "hold"}
        a = self.assets[asset]
        self.settle_pending(asset, t, open_p)
        self.last_close[asset] = close_p

        # indicators
        a.closes.append(close_p)
        if len(a.closes) > 400:
            a.closes = a.closes[-400:]
        kf = 2 / (EMA_FAST + 1)
        ks = 2 / (EMA_SLOW + 1)
        a.ema_fast = close_p if a.ema_fast is None else a.ema_fast + kf * (close_p - a.ema_fast)
        a.ema_slow = close_p if a.ema_slow is None else a.ema_slow + ks * (close_p - a.ema_slow)
        if a.qty > 0 and a.high_since_entry is not None:
            a.high_since_entry = max(a.high_since_entry, close_p)

        eq = self.equity()
        self.peak_equity = max(self.peak_equity, eq)
        if self.cooldown > 0:
            self.cooldown -= 1

        # portfolio circuit breaker: flatten everything, then sit out
        if eq < self.peak_equity * (1 - DD_LIMIT) and self.cooldown == 0:
            self.cooldown = DD_COOLDOWN
            if a.qty > 0:
                a.pending = ("sell", 100, t)
                return {"action": "sell", "pct": 100}
            return {"action": "hold"}
        if self.cooldown > 0:
            if a.qty > 0:
                a.pending = ("sell", 100, t)
                return {"action": "sell", "pct": 100}
            return {"action": "hold"}

        separation = (a.ema_fast - a.ema_slow) / a.ema_slow if a.ema_slow else 0.0
        uptrend = (len(a.closes) >= EMA_SLOW and a.ema_fast > a.ema_slow
                   and close_p > a.ema_slow and self.momentum(a) > 0
                   and separation >= MIN_SEPARATION)
        a.up_streak = a.up_streak + 1 if uptrend else 0

        # exits first: trend break or a stop
        if a.qty > 0:
            trend_break = len(a.closes) >= EMA_SLOW and a.ema_fast < a.ema_slow
            fast_cross = bool(EXIT_ON_FAST_CROSS) and close_p < a.ema_fast
            stopped = (a.entry_price is not None and close_p < a.entry_price * HARD_STOP) or \
                      (a.high_since_entry is not None and close_p < a.high_since_entry * TRAIL_STOP)
            if trend_break or fast_cross or stopped:
                a.pending = ("sell", 100, t)
                return {"action": "sell", "pct": 100}
            return {"action": "hold"}

        # entries: confirmed uptrend, sized against the other trending assets
        if a.up_streak >= CONFIRM_CANDLES:
            weights = {}
            for name, other in self.assets.items():
                if other.qty == 0 and other.up_streak >= CONFIRM_CANDLES:
                    weights[name] = max(self.momentum(other), 0.001)
                elif other.qty > 0:
                    weights[name] = 0.0
            total_w = sum(weights.values())
            if total_w > 0 and weights.get(asset, 0) > 0:
                share = TARGET_INVESTED * weights[asset] / total_w
                pct = int(min(share, MAX_PER_ASSET) * 100)
                if pct >= MIN_BUY_PCT:
                    a.pending = ("buy", pct, t)
                    return {"action": "buy", "pct": pct}
        return {"action": "hold"}


def main():
    bot = Bot()
    out = sys.stdout
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").strip()
        try:
            candle = json.loads(line) if line else {}
        except ValueError:
            candle = {}
        decision = bot.decide(candle) if isinstance(candle, dict) else {"action": "hold"}
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
