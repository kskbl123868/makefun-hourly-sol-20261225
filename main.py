"""Long-only hourly momentum for the make.fun Solana bars replay."""

import os
import sys
from collections import deque
from dataclasses import dataclass
from statistics import median

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
from makefun_bars import BPS, BarsState, run


# Returns, ranges, risk budgets and trading costs are in basis points.
FAST = 3
SLOW = 9
ENTRY = 2.5       # multiples of the base round-trip cost
TRAIL = 1.3       # multiples of median true range
RISK = 20         # equity at risk for one typical range, before size caps
MAX_NAMES = 4
MAX_IMPACT = 8    # one-way estimate at closing pool depth
MAX_GROSS = 8000
HALT = 600
MIN_TRADES = 8
TRIAL_START = 48
TRIAL_WEIGHT = 25


def change(end, start):
    return BPS * (end - start) / start


@dataclass
class Signal:
    symbol: str
    last: float
    body: float
    fast: float
    slow: float
    efficiency: float
    volatility: float
    location: float
    depth: float
    activity: float

    def liquidity(self, equity):
        # Half credit when a 10% allocation would move the pool by 5 bp.
        return self.depth / (self.depth + 200 * equity)


def measure(symbol, bars):
    """Use consecutive bars only. Depth is the equivalent single pool in micro-USDC."""
    latest = bars[-1]
    close = int(latest["c"])
    high, low = int(latest["h"]), int(latest["l"])
    previous = int(bars[-2]["c"])
    ranges = []
    path = 0
    volumes = []
    for i in range(1, len(bars)):
        bar = bars[i]
        anchor = int(bars[i - 1]["c"])
        span = max(int(bar["h"]), anchor) - min(int(bar["l"]), anchor)
        ranges.append(BPS * span / anchor)
        path += abs(int(bar["c"]) - anchor)
        if bar["v"] is not None and i < len(bars) - 1:
            volumes.append(int(bar["v"]))

    volatility = max(25, median(ranges))
    location = (close - low) / (high - low) if high > low else 0.5
    depth = 1 / sum(1 / int(d) for d in latest["c_depth"])
    # Comparing each token to its own volume history avoids mixing base units.
    usual = median(volumes) if volumes else 0
    activity = 1.0
    if latest["v"] is not None and usual > 0:
        activity = min(2.0, int(latest["v"]) / usual)
    start = int(bars[0]["c"])
    return Signal(
        symbol=symbol,
        last=change(close, previous),
        body=change(close, int(latest["o"])),
        fast=change(close, int(bars[-1 - FAST]["c"])),
        slow=change(close, start),
        efficiency=(close - start) / max(1, path),
        volatility=volatility,
        location=location,
        depth=depth,
        activity=activity,
    )


def group(symbol):
    # The staking token and SOL carry nearly the same market risk.
    return "SOL" if symbol == "JITOSOL" else symbol


@dataclass
class Position:
    opened: int
    peak: int
    width: float
    trial: bool
    exiting: bool = False


class Strategy:
    def __init__(self):
        self.history = {}
        self.book = {}
        self.cooldown = {}
        self.high_water = 0
        self.halted = False
        self.trades = 0
        self.pending_trials = set()

    def observe(self, state, batch):
        signals = {}
        current = {b["symbol"]: b for b in sorted(batch["bars"], key=lambda b: b["symbol"])}
        for symbol in sorted(state.symbols):
            bars = self.history.setdefault(symbol, deque(maxlen=SLOW + 1))
            bar = current.get(symbol)
            if not bar or int(bar["c"]) <= 0:
                bars.clear()
                continue
            bars.append(bar)
            if len(bars) > FAST and all(int(d) > 0 for d in bar["c_depth"]):
                signals[symbol] = measure(symbol, bars)
        return signals

    def exits(self, state, signals):
        """Reconcile against actual holdings and keep retrying unfilled sales."""
        orders = []
        for symbol in sorted(self.book):
            if symbol not in state.positions:
                del self.book[symbol]
                self.cooldown[symbol] = state.seq + FAST
        for symbol in sorted(state.positions):
            holding = state.positions[symbol]
            close = state.close(symbol)
            sig = signals.get(symbol)
            if symbol not in self.book:
                width = TRAIL * sig.volatility if sig else 100
                # Anchor the trail to cost including fees, even on a red first bar.
                basis = close * holding.cost // max(1, state.value(symbol, holding.qty))
                self.book[symbol] = Position(
                    state.seq, basis, min(450, max(80, width)), symbol in self.pending_trials
                )
            pos = self.book[symbol]
            pos.peak = max(close, pos.peak)
            if self.halted or change(close, pos.peak) <= -pos.width:
                pos.exiting = True
            if sig and sig.last < -0.5 * sig.volatility and sig.location < 0.35:
                pos.exiting = True
            if sig and state.seq - pos.opened >= FAST and sig.fast <= 0:
                pos.exiting = True
            if pos.trial and state.seq - pos.opened >= 2:
                pos.exiting = True
            # Harvest mature positions if a one-way market never triggered a sale.
            if (state.seq - state.warmup_bars >= 60
                    and self.trades + len(orders) < MIN_TRADES
                    and state.seq - pos.opened >= 12):
                pos.exiting = True
            if pos.exiting:
                orders.append({"side": "sell", "symbol": symbol, "qty": holding.qty,
                               "max_slippage_bps": BPS})
        return orders

    def candidates(self, state, signals):
        if len(signals) < 5:
            return []
        fees = state.hello["fees"]
        friction = max(1, 2 * (fees["fee_bps"] + fees["slippage_bps"]))
        market = [signals[symbol] for symbol in sorted(signals)]
        thrust = median(min(s.last, s.body) for s in market)
        location = median(s.location for s in market)
        prior = median(s.fast - s.last for s in market)
        # Avoid chasing a move already well underway before this bar.
        fresh = (thrust >= ENTRY * friction and location >= 0.7 and
                 prior <= 0.5 * thrust and sum(s.body > 0 for s in market) >= 5)
        persistent = median(s.slow for s in market) > 0
        # A smooth, broad trend can clear the fast-move ceiling every hour.
        # Require two full fast windows and a high net gain per unit of path.
        steady = sum(s.efficiency >= 0.7 and len(self.history[s.symbol]) > 2 * FAST
                     for s in market) >= 5
        ranked = []
        for s in market:
            symbol = s.symbol
            if state.seq < self.cooldown.get(symbol, 0):
                continue
            if s.last <= 0 or s.location < 0.65 or s.body <= 0:
                continue
            sustained = (steady and s.efficiency >= 0.7 and s.slow > 3 * s.volatility
                         and s.fast > 0 and s.last <= 1.5 * s.volatility)
            if fresh and min(s.body, s.last) > max(0.5 * s.volatility, friction):
                # Scale down marginal signals even when the weight cap binds.
                conviction = min(1.0, (thrust / (3.5 * friction)) ** 3)
            elif sustained:
                conviction = 0.75
            elif (persistent and s.efficiency > 0.55 and s.fast > 0 and
                  s.slow > 3 * s.volatility and s.fast < 2 * s.volatility):
                # Use less capital for a single leader in a mixed market.
                conviction = 0.25
            else:
                continue
            risk_size = state.equity * RISK / s.volatility
            full = min(risk_size, s.depth * MAX_IMPACT / BPS, state.weight_room(symbol))
            size = int(full * conviction)
            impact = BPS * size / s.depth
            cost = friction + 2 * impact
            move = max(s.last, s.fast, s.slow / 2 if sustained else 0)
            if move < 1.5 * cost:
                continue
            trend = (0.5 * (s.last + s.body) - cost) / s.volatility + s.efficiency
            score = trend + 0.6 * s.liquidity(state.equity) + 0.25 * s.activity
            ranked.append((-score, symbol, size, False))
        return sorted(ranked)

    def trial_candidates(self, state, signals):
        """Small relative-strength basket when the first two days brought few fills."""
        ranked = []
        for symbol in sorted(signals):
            s = signals[symbol]
            if state.seq < self.cooldown.get(symbol, 0):
                continue
            strength = (s.fast + 0.25 * s.slow) / s.volatility
            score = strength + s.liquidity(state.equity) + 0.25 * s.activity
            size = min(state.equity * TRIAL_WEIGHT // BPS, int(s.depth * MAX_IMPACT / BPS),
                       state.weight_room(symbol))
            ranked.append((-score, symbol, size, True))
        return sorted(ranked)

    def on_batch(self, state: BarsState, batch):
        signals = self.observe(state, batch)
        if state.warming_up:
            return []
        fills = sorted(batch["fills"], key=lambda f: f["symbol"])
        self.trades += sum(f["status"] == "filled" for f in fills)
        self.high_water = max(self.high_water, state.equity)
        if state.equity * BPS <= self.high_water * (BPS - HALT):
            self.halted = True
        caps = state.hello["caps"]
        limit = caps["max_orders_per_bar"]
        orders = self.exits(state, signals)[:limit]
        self.pending_trials.clear()
        if self.halted:
            return orders

        # A sale releases neither cash nor a slot until the next batch.
        cash = state.cash - state.equity * (BPS - MAX_GROSS) // BPS
        floor = max(1, int(state.hello["fees"]["min_notional_quote_units"]))
        groups = {group(symbol) for symbol in sorted(state.positions)}
        slots = min(MAX_NAMES, caps["max_open_positions"]) - len(state.positions)
        ideas = self.candidates(state, signals)
        if state.seq - state.warmup_bars >= TRIAL_START and self.trades < MIN_TRADES:
            ideas += self.trial_candidates(state, signals)
        # Only time-limited trials get credit for a future exit here. Recompute
        # every bar so a rejected order cannot inflate the actual trade count.
        planned = self.trades + len(orders)
        planned += sum(p.trial and not p.exiting for _, p in sorted(self.book.items()))
        for _, symbol, size, trial in ideas:
            if len(orders) >= limit or slots <= 0:
                break
            if trial and planned >= MIN_TRADES:
                break
            amount = min(size, cash)
            if group(symbol) in groups or amount < floor:
                continue
            orders.append({"side": "buy", "symbol": symbol, "notional_quote_units": amount,
                           "max_slippage_bps": 75})
            groups.add(group(symbol))
            if trial:
                self.pending_trials.add(symbol)
            planned += 2 if trial else 1
            cash -= amount
            slots -= 1
        return orders


if __name__ == "__main__":
    run(Strategy().on_batch)
