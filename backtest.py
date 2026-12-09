#!/usr/bin/env python3
"""Local backtester for the make.fun BTC Ledger protocol (dev dataset).

Replicates the replay rules as documented in the kit:
- start with 1.0 BTC cash, no positions
- a decision on an asset's candle fills at that asset's NEXT candle open
- buy pct = percent of total holdings (cash + positions at latest close)
- sell pct = percent of that asset's position (100 = full exit)
- every fill pays a 0.3% fee
- equity is marked at each step's closes; drawdown is the worst
  peak-to-trough fall of the equity curve

Usage: python3 backtest.py <strategy-module.py> [args...]
The strategy module must expose decide(state, candle) -> dict, or be a
stdin/stdout bot run as a subprocess with --stdio.
"""
import gzip
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

KIT = Path.home() / "workspace/makefun/kit-btc-ledger"
FEE = 0.003
PBTC = 1e12


def load_candles():
    """Load the dev dataset (USD prices scaled 1e12) and convert each asset
    to BTC-quoted prices exactly as the RULES describe: open and close use
    BTC's own open and close; high uses BTC's low; low uses BTC's high."""
    kit_dir = next(KIT.glob("*kit*"))
    raw = {}
    for asset in ["BTC", "ETH", "SOL", "RAY"]:
        path = kit_dir / "dataset" / "candles" / f"{asset}.ndjson.gz"
        with gzip.open(path, "rt") as f:
            raw[asset] = {c["t"]: c for c in map(json.loads, f)}
    steps = []
    for t in sorted(raw["BTC"]):
        b = raw["BTC"][t]
        step = {"_t": t}
        for asset in ["ETH", "SOL", "RAY"]:
            a = raw[asset][t]
            step[asset] = {
                "open": int(a["o"]) / int(b["o"]),
                "close": int(a["c"]) / int(b["c"]),
                "high": int(a["h"]) / int(b["l"]),
                "low": int(a["l"]) / int(b["h"]),
            }
        steps.append(step)
    return steps


def run_stdio(bot_path, steps):
    proc = subprocess.Popen(
        [sys.executable, "-P", "-s", str(bot_path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    cash, pos, pending = 1.0, {}, {}
    equity_curve = []
    order = ["ETH", "SOL", "RAY"]
    times = sorted({t for t in range(len(steps))})
    for i, step in enumerate(steps):
        # fill pending orders at this step's open
        for asset, (side, pct) in list(pending.items()):
            if asset not in step:
                continue
            price = step[asset]["open"]
            if side == "buy":
                equity = cash + sum(pos[a] * steps[i - 1][a]["close"] for a in pos)
                spend = min(cash, equity * pct / 100)
                qty = spend * (1 - FEE) / price
                if qty > 0:
                    pos[asset] = pos.get(asset, 0.0) + qty
                    cash -= spend
            else:
                held = pos.get(asset, 0.0)
                qty = held * pct / 100
                if qty > 0:
                    cash += qty * price * (1 - FEE)
                    pos[asset] = held - qty
                    if pos[asset] <= 1e-15:
                        del pos[asset]
            del pending[asset]
        for asset in order:
            if asset not in step:
                continue
            c = step[asset]
            line = json.dumps({"asset": asset, "t": step["_t"],
                               "open": str(int(c["open"] * PBTC)),
                               "high": str(int(c["high"] * PBTC)),
                               "low": str(int(c["low"] * PBTC)),
                               "close": str(int(c["close"] * PBTC)),
                               "volume": "0"})
            proc.stdin.write(line + "\n")
            proc.stdin.flush()
            answer = proc.stdout.readline()
            try:
                d = json.loads(answer)
            except ValueError:
                d = {"action": "hold"}
            if d.get("action") in ("buy", "sell"):
                pending[asset] = (d["action"], int(d["pct"]))
        equity = cash + sum(pos[a] * step[a]["close"] for a in pos if a in step)
        equity_curve.append(equity)
    proc.stdin.close()
    proc.wait()
    return equity_curve, cash, pos


def report(name, curve):
    peak, max_dd, worst = curve[0], 0.0, 0.0
    for v in curve:
        peak = max(peak, v)
        dd = (peak - v) / peak if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
    print(f"{name:34s} final {curve[-1]:.6f} BTC   max drawdown {max_dd*100:5.2f}%")


if __name__ == "__main__":
    steps = load_candles()
    print(f"dev dataset: {len(steps)} steps")
    report("hold (do nothing)", [1.0] * len(steps))
    curve, _, _ = run_stdio(sys.argv[1], steps)
    report(Path(sys.argv[1]).name, curve)
