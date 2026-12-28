#!/usr/bin/env python3
"""Solana 1H paper-trading bot for the agent-fun/bars-replay/v1 protocol.

Strategy (long-only, deterministic, no network, stdlib only):
  Cross-sectional risk-adjusted momentum rotation with a market-breadth
  deployment dial. Every 6 tradable bars the bot ranks every symbol by a
  blend of 6h/12h/24h returns divided by recent hourly volatility, keeps
  the strongest names that are also in an uptrend, and sizes them by
  inverse volatility (capped per symbol). How much capital is deployed at
  all depends on breadth: when most symbols trend up the bot is nearly
  fully invested, when the tape is weak it keeps most capital in cash and
  holds only small positions in the relative leaders -- which is how it
  aims to beat an equal-weight buy-and-hold in both directions over a
  72-hour forward window. Between rebalances, a hard stop (-4.5% versus
  cost) and a trailing stop (-4% from the best close since entry, once in
  profit) cut losers without waiting for the next rotation.

Protocol: newline-delimited JSON on stdin/stdout. The harness sends one
hello line, then batch lines (bars, fills, account), then done. The bot
answers every batch with exactly one reply line echoing its seq, carrying
orders (buy by notional, sell by quantity). Orders decided on a batch
fill at the next bar's open, so all decisions use closes already seen.
"""

import json
import math
import sys

REBALANCE_EVERY = 6          # tradable bars between rotations
TOP_K = 3                    # symbols held at once
MAX_WEIGHT = 0.24            # per-symbol cap (harness cap is 25%)
HARD_STOP = 0.955            # sell if position value < 95.5% of cost
TRAIL_STOP = 0.96            # sell if close < 96% of best close since entry
MIN_TRADE_FRAC = 0.035       # ignore rebalances smaller than 3.5% of equity
MAX_SLIPPAGE_BPS = 90


def ema(values, span):
    if not values:
        return 0.0
    k = 2.0 / (span + 1.0)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1.0 - k)
    return out


def stdev(values):
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


class Bot:
    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.price_scale = {s["symbol"]: s["price_scale"] for s in hello["symbols"]}
        self.qty_scale = {s["symbol"]: s["qty_scale"] for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.caps = hello["caps"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {s: [] for s in self.symbols}
        self.peak = {}       # symbol -> best close while held
        self.filled = 0      # filled orders seen (guardrail: >= 8 trades)
        self.tradable = 0    # batches at/after warmup

    # -- valuation helpers -------------------------------------------------
    def position_value(self, symbol, qty_int):
        """Current value of a position in quote units, at the last close."""
        closes = self.closes[symbol]
        if not closes or qty_int <= 0:
            return 0.0
        price_int = closes[-1] * (10 ** self.price_scale[symbol])
        scale = self.qty_scale[symbol] + self.price_scale[symbol] - self.quote_scale
        return qty_int * price_int / (10 ** scale)

    # -- signal ------------------------------------------------------------
    def features(self, symbol):
        closes = self.closes[symbol]
        if len(closes) < 13 or closes[-1] <= 0:
            return None

        def ret(hours):
            if len(closes) <= hours or closes[-1 - hours] <= 0:
                return 0.0
            return closes[-1] / closes[-1 - hours] - 1.0

        logrets = [
            math.log(closes[i] / closes[i - 1])
            for i in range(max(1, len(closes) - 24), len(closes))
            if closes[i] > 0 and closes[i - 1] > 0
        ]
        vol = max(stdev(logrets), 0.0015)
        r6, r12, r24 = ret(6), ret(12), ret(24)
        momentum = 0.45 * r6 + 0.35 * r12 + 0.20 * r24
        score = momentum / (vol * math.sqrt(12.0) + 0.002)
        fast = ema(closes[-21:], 8)
        slow = ema(closes[-21:], 21)
        trend_up = closes[-1] > slow * 0.995 and fast > slow * 0.998
        return {
            "symbol": symbol, "score": score, "momentum": momentum,
            "r6": r6, "r12": r12, "vol": vol, "trend_up": trend_up,
        }

    def targets(self, equity):
        """Return {symbol: target_weight} for this rotation."""
        feats = [f for f in (self.features(s) for s in self.symbols) if f]
        if not feats or equity <= 0:
            return {}
        breadth = sum(1 for f in feats if f["trend_up"] and f["r12"] > 0) / len(feats)
        if breadth >= 0.57:
            deploy = 0.92
        elif breadth >= 0.43:
            deploy = 0.72
        elif breadth >= 0.29:
            deploy = 0.45
        else:
            deploy = 0.25
        ranked = sorted(feats, key=lambda f: (-f["score"], f["symbol"]))
        picked = [
            f for f in ranked
            if f["score"] > 0 and (f["trend_up"] or f["r6"] > 0.01)
        ][:TOP_K]
        if not picked:
            # Weak tape: small probe in the two relative leaders keeps the
            # bot participating (and trading) while cash does the defending.
            picked = ranked[:2]
            deploy = min(deploy, 0.15)
        inv_vol = {f["symbol"]: 1.0 / f["vol"] for f in picked}
        total = sum(inv_vol.values())
        weights = {}
        for f in picked:
            weights[f["symbol"]] = min(MAX_WEIGHT, deploy * inv_vol[f["symbol"]] / total)
        return weights

    # -- order construction --------------------------------------------------
    def decide(self, batch):
        seq = batch["seq"]
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym in self.closes:
                self.closes[sym].append(int(bar["c"]) / (10 ** self.price_scale[sym]))
        self.filled += sum(1 for f in batch["fills"] if f["status"] == "filled")
        if seq < self.warmup:
            return []
        self.tradable += 1

        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        held = {}
        for pos in account["positions"]:
            qty = int(pos["qty"])
            if qty > 0:
                held[pos["symbol"]] = {
                    "qty": qty,
                    "cost": int(pos["cost_quote_units"]),
                    "value": self.position_value(pos["symbol"], qty),
                }
        for sym in list(self.peak):
            if sym not in held:
                del self.peak[sym]
        for sym in held:
            last = self.closes[sym][-1] if self.closes[sym] else 0.0
            self.peak[sym] = max(self.peak.get(sym, last), last)

        orders = []
        counter = [0]

        def sell(sym, qty):
            if qty <= 0 or len(orders) >= self.caps["max_orders_per_bar"]:
                return
            counter[0] += 1
            orders.append({
                "side": "sell",
                "client_id": f"o{seq}-{counter[0]}-{sym.lower()}",
                "symbol": sym,
                "qty": str(int(qty)),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })

        def buy(sym, notional):
            nonlocal cash
            notional = int(min(notional, cash * 0.98))
            if notional < max(self.min_notional, 1):
                return
            if len(orders) >= self.caps["max_orders_per_bar"]:
                return
            counter[0] += 1
            orders.append({
                "side": "buy",
                "client_id": f"o{seq}-{counter[0]}-{sym.lower()}",
                "symbol": sym,
                "notional_quote_units": str(notional),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
            cash -= notional

        # Stops run every bar, ahead of any rotation.
        stopped = set()
        for sym in sorted(held):
            pos = held[sym]
            last = self.closes[sym][-1] if self.closes[sym] else 0.0
            hard = pos["cost"] > 0 and pos["value"] < pos["cost"] * HARD_STOP
            trail = (
                pos["value"] > pos["cost"] > 0
                and self.peak.get(sym, last) > 0
                and last < self.peak[sym] * TRAIL_STOP
            )
            if hard or trail:
                sell(sym, pos["qty"])
                stopped.add(sym)

        is_rotation = (self.tradable - 1) % REBALANCE_EVERY == 0
        # Late in the window, make sure the minimum-trade guardrail is met.
        if self.tradable >= 44 and self.filled + len(orders) < 10:
            is_rotation = True
        if not is_rotation or equity <= 0:
            return orders

        weights = self.targets(equity)
        # Exit names that fell out of the target set; trim overweight ones.
        for sym in sorted(held):
            if sym in stopped:
                continue
            pos = held[sym]
            target_value = equity * weights.get(sym, 0.0)
            if target_value <= 0:
                sell(sym, pos["qty"])
            elif pos["value"] > target_value * 1.5 and pos["value"] > 0:
                excess_frac = 1.0 - target_value / pos["value"]
                sell(sym, int(pos["qty"] * excess_frac))
        # Buy up to target where the gap is worth the fees.
        for sym in sorted(weights, key=lambda s: -weights[s]):
            if sym in stopped:
                continue
            current = held.get(sym, {}).get("value", 0.0)
            gap = equity * weights[sym] - current
            if gap > max(equity * MIN_TRADE_FRAC, self.min_notional * 3):
                buy(sym, gap)
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.decide(msg) if bot is not None else []
            out.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":"),
            ) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
