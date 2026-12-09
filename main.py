#!/usr/bin/env python3
"""BTC Ledger bot: trend-following with a full internal ledger.

Strategy in one paragraph: capital first, trend second. An asset
(ETH, SOL, RAY, all quoted in BTC) is only bought when its trend is
proven several ways at once -- fast EMA above slow EMA, close above
the slow EMA, the slow EMA itself rising, 48-candle momentum above
+1%, and recent per-candle movement calm enough that it is a trend
and not chop -- confirmed on three consecutive candles. Positions
start at the protocol's minimum size and only grow, one step at a
time, once they are already in profit, so a false start costs little.
Exits are full and immediate on a trend break or a stop; an asset
that was just exited sits out for a while, and a portfolio drawdown
breaker flattens everything, sits out longer after every trip, and
never lets a run that was once 5% up fall back below break-even.
The first version of this bot finished near the bottom of the live
board: it traded too eagerly in markets without a trend. This version
was rebuilt and stress-tested across synthetic downtrend, chop,
crash and random-walk markets, where it now stays close to 1.0 BTC
instead of bleeding, while still capturing strong trends.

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
MOMENTUM_LOOKBACK = _param("BL_MOMENTUM_LOOKBACK", 48)
CONFIRM_CANDLES = _param("BL_CONFIRM_CANDLES", 3)
MIN_MOMENTUM = _param("BL_MIN_MOMENTUM", 0.01)   # 48-candle momentum must exceed +1% to call it a trend
SLOPE_LOOKBACK = _param("BL_SLOPE_LOOKBACK", 16)  # the slow EMA itself must be rising over this span
TARGET_INVESTED = _param("BL_TARGET_INVESTED", 0.60)   # share of equity deployed across trending assets
MAX_PER_ASSET = _param("BL_MAX_PER_ASSET", 0.40)       # cap for one asset, share of equity
MIN_BUY_PCT = 20            # protocol minimum order size, % of total holdings
TOPUP_TRIGGER = _param("BL_TOPUP_TRIGGER", 1.02)  # add to a position only once it is up this much
VOL_LOOKBACK = _param("BL_VOL_LOOKBACK", 32)      # candles used to measure chop
VOL_MAX = _param("BL_VOL_MAX", 0.0085)            # above this mean |move| per candle, stay out: it is chop, not trend
TRAIL_STOP = _param("BL_TRAIL_STOP", 0.97)    # sell if close < this share of the highest close since entry
HARD_STOP = _param("BL_HARD_STOP", 0.97)      # sell if close < this share of the fill price
EXIT_ON_FAST_CROSS = _param("BL_EXIT_ON_FAST_CROSS", 0)  # also exit when the close falls under the fast EMA (off: it whipsaws)
MIN_SEPARATION = _param("BL_MIN_SEPARATION", 0.002)      # minimum EMA separation to call it a trend
DD_LIMIT = _param("BL_DD_LIMIT", 0.04)        # portfolio drawdown that triggers the breaker
DD_COOLDOWN = _param("BL_DD_COOLDOWN", 16)     # candles to sit out after the breaker trips (grows per trip)
REENTRY_COOLDOWN = _param("BL_REENTRY_COOLDOWN", 24)  # candles an asset sits out after any exit


class Asset:
    def __init__(self):
        self.closes = []          # close prices in BTC (float)
        self.ema_fast = None
        self.ema_slow = None
        self.ema_slow_hist = []   # recent slow-EMA values, for the slope check
        self.qty = 0.0            # units held (assumed, mirrors the replay)
        self.pending = None       # (side, pct, decided_t)
        self.entry_price = None   # fill price of the current position
        self.high_since_entry = None
        self.up_streak = 0        # consecutive candles with an uptrend signal
        self.reentry_block = 0    # candles left before this asset may be bought again


class Bot:
    def __init__(self):
        self.cash = 1.0
        self.assets = {a: Asset() for a in ASSETS}
        self.last_close = {}
        self.peak_equity = 1.0
        self.cooldown = 0
        self.breaker_trips = 0    # each trip makes the next sit-out longer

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

        if a.reentry_block > 0:
            a.reentry_block -= 1
        # portfolio circuit breaker: flatten everything, then sit out.
        # Once equity has been 5% up, the trigger never drops below 1.0:
        # a winning run must not be handed back.
        floor = 1.0 if self.peak_equity >= 1.05 else 0.0
        trigger = max(self.peak_equity * (1 - DD_LIMIT), floor)
        if eq < trigger and self.cooldown == 0:
            self.breaker_trips += 1
            self.cooldown = DD_COOLDOWN * (4 ** (self.breaker_trips - 1))
            if a.qty > 0:
                a.reentry_block = REENTRY_COOLDOWN
                a.pending = ("sell", 100, t)
                return {"action": "sell", "pct": 100}
            return {"action": "hold"}
        if self.cooldown > 0:
            if a.qty > 0:
                a.reentry_block = REENTRY_COOLDOWN
                a.pending = ("sell", 100, t)
                return {"action": "sell", "pct": 100}
            return {"action": "hold"}

        a.ema_slow_hist.append(a.ema_slow)
        if len(a.ema_slow_hist) > 256:
            a.ema_slow_hist = a.ema_slow_hist[-256:]
        slope_ok = (len(a.ema_slow_hist) > SLOPE_LOOKBACK
                    and a.ema_slow > a.ema_slow_hist[-1 - SLOPE_LOOKBACK])
        vol_ok = True
        if len(a.closes) > VOL_LOOKBACK:
            window = a.closes[-1 - VOL_LOOKBACK:]
            mean_move = sum(abs(window[i] / window[i - 1] - 1)
                            for i in range(1, len(window))) / VOL_LOOKBACK
            vol_ok = mean_move < VOL_MAX
        separation = (a.ema_fast - a.ema_slow) / a.ema_slow if a.ema_slow else 0.0
        uptrend = (len(a.closes) >= EMA_SLOW and a.ema_fast > a.ema_slow
                   and close_p > a.ema_slow and self.momentum(a) > MIN_MOMENTUM
                   and separation >= MIN_SEPARATION and slope_ok and vol_ok)
        a.up_streak = a.up_streak + 1 if uptrend else 0

        # exits first: trend break or a stop
        if a.qty > 0:
            trend_break = len(a.closes) >= EMA_SLOW and a.ema_fast < a.ema_slow
            fast_cross = bool(EXIT_ON_FAST_CROSS) and close_p < a.ema_fast
            stopped = (a.entry_price is not None and close_p < a.entry_price * HARD_STOP) or \
                      (a.high_since_entry is not None and close_p < a.high_since_entry * TRAIL_STOP)
            if trend_break or fast_cross or stopped:
                a.reentry_block = REENTRY_COOLDOWN
                a.pending = ("sell", 100, t)
                return {"action": "sell", "pct": 100}
            # scale in: the position is proving itself, add one more
            # minimum-size step towards the cap while the trend holds
            if (a.entry_price is not None and close_p > a.entry_price * TOPUP_TRIGGER
                    and a.up_streak >= CONFIRM_CANDLES):
                share_now = a.qty * close_p / eq if eq > 0 else 0.0
                if share_now + MIN_BUY_PCT / 100 <= MAX_PER_ASSET + 0.01:
                    a.pending = ("buy", MIN_BUY_PCT, t)
                    return {"action": "buy", "pct": MIN_BUY_PCT}
            return {"action": "hold"}

        # entries: confirmed uptrend, but start with the minimum size —
        # a new position must prove itself before it gets a second step
        if a.up_streak >= CONFIRM_CANDLES and a.reentry_block == 0:
            weights = {}
            for name, other in self.assets.items():
                if other.qty == 0 and other.up_streak >= CONFIRM_CANDLES:
                    weights[name] = max(self.momentum(other), 0.001)
                elif other.qty > 0:
                    weights[name] = 0.0
            total_w = sum(weights.values())
            if total_w > 0 and weights.get(asset, 0) > 0:
                share = TARGET_INVESTED * weights[asset] / total_w
                if share >= MIN_BUY_PCT / 100:
                    a.pending = ("buy", MIN_BUY_PCT, t)
                    return {"action": "buy", "pct": MIN_BUY_PCT}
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
