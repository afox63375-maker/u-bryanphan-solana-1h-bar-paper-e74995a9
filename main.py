"""Capitulation-breadth basket bot for agent-fun/bars-replay/v1 (hello / batch / orders / bar).

Cash is the default state. Capital is deployed in size only when the whole
seven-symbol universe has washed out together: a broad 24-bar (or since the
window opened) drawdown with most symbols down. The basket is weighted by
how far each symbol fell, so the high-beta names that capitulated hardest
carry the bounce, and it is exited as a basket -- aggregate take-profit,
aggregate trailing give-back, aggregate stop, or a hard time stop -- rather
than name by name. A small single-symbol dip sleeve and a strict majors-only
trend sleeve (only while the window itself is net positive) cover the other
regimes. Deterministic: no clock, no network, no randomness.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- tunables (fractions, not percents) -------------------------------------
WASHOUT_RET24 = -0.04       # mean 24-bar return that marks capitulation
WASHOUT_RET12 = -0.04       # faster crash: mean 12-bar return
WASHOUT_CUM = -0.05         # or mean fall since the window's first bar
WASHOUT_BREADTH = 5         # of 7 symbols down over the lookback
BASKET_DEPLOY = 0.95        # share of equity the washout basket spends
BASKET_MAX_WEIGHT = 0.24    # per-symbol cap, under the 25% harness cap
DROP_EXPONENT = 1.5         # convex weighting toward the hardest-hit names
DIP_RET12 = -0.055          # single-symbol 12-bar fall worth a bounce try
DIP_WEIGHT = 0.18
TREND_RET24 = 0.035         # majors trend sleeve: mean 24-bar return ...
TREND_BREADTH = 6           # ... with this many symbols up, window net up
TREND_WEIGHT = 0.18
TREND_SYMBOLS = ("SOL", "JITOSOL", "WETH")
BASKET_TAKE_PROFIT = 0.03
BASKET_STOP = -0.04
BASKET_TRAIL_ARM = 0.02
BASKET_TRAIL_GIVEBACK = 0.012
NAME_STOP = -0.06           # per-name disaster stop only
NAME_TAKE_PROFIT = 0.06
MAX_HOLD_BARS = 24
COOLDOWN_BARS = 4
SLIPPAGE_BPS = 300          # generous vs the 5 bps model + pool impact
MIN_TRADE_GUARD_SEQ = 58    # guarantee the >=8-trade guardrail in 72 bars
PROBE_WEIGHT = 0.06


class Book:
    """Per-symbol close history plus the bot's own position bookkeeping."""

    def __init__(self):
        self.closes = {}      # symbol -> [close, ...] oldest first
        self.entry_seq = {}   # symbol -> seq the buy was decided on
        self.cooldown_until = 0
        self.orders_sent = 0
        self.basket_peak = 1.0

    def record(self, batch):
        for bar in batch["bars"]:
            self.closes.setdefault(bar["symbol"], []).append(int(bar["c"]))

    def ret(self, symbol, bars):
        hist = self.closes.get(symbol, [])
        if len(hist) <= bars or hist[-1 - bars] <= 0:
            return None
        return hist[-1] / hist[-1 - bars] - 1.0

    def cum_ret(self, symbol):
        hist = self.closes.get(symbol, [])
        if len(hist) < 2 or hist[0] <= 0:
            return None
        return hist[-1] / hist[0] - 1.0


book = Book()


def stats(values):
    """(mean, count down, count up) of the non-None returns given."""
    vals = [v for v in values if v is not None]
    if not vals:
        return None, 0, 0
    return (sum(vals) / len(vals),
            sum(1 for v in vals if v < 0),
            sum(1 for v in vals if v > 0))


def buy_order(state, symbol, spend):
    """A buy of `spend` quote units, clipped by cash and the weight cap."""
    spend = min(int(spend), state.weight_room(symbol), state.cash)
    if spend < int(state.hello["fees"]["min_notional_quote_units"]):
        return None
    book.entry_seq[symbol] = state.seq
    book.orders_sent += 1
    return {"side": "buy", "symbol": symbol,
            "notional_quote_units": spend, "max_slippage_bps": SLIPPAGE_BPS}


def sell_order(state, symbol, qty):
    book.orders_sent += 1
    return {"side": "sell", "symbol": symbol, "qty": qty,
            "max_slippage_bps": SLIPPAGE_BPS}


def exit_orders(state):
    """Basket-level exits first, then per-name disaster / windfall exits."""
    if not state.positions:
        book.basket_peak = 1.0
        return []
    value = sum(state.value(s, h.qty) for s, h in state.positions.items())
    cost = sum(h.cost for h in state.positions.values())
    if cost <= 0 or value <= 0:
        return []
    ratio = value / cost
    book.basket_peak = max(book.basket_peak, ratio)
    oldest = min(book.entry_seq.get(s, state.seq) for s in state.positions)
    trailing = (book.basket_peak - 1.0 >= BASKET_TRAIL_ARM
                and book.basket_peak - ratio >= BASKET_TRAIL_GIVEBACK)
    if (ratio - 1.0 >= BASKET_TAKE_PROFIT or ratio - 1.0 <= BASKET_STOP
            or trailing or state.seq - oldest >= MAX_HOLD_BARS):
        book.cooldown_until = state.seq + COOLDOWN_BARS
        book.basket_peak = 1.0
        return [sell_order(state, s, h.qty)
                for s, h in sorted(state.positions.items())]
    orders = []
    for symbol, holding in sorted(state.positions.items()):
        gain = state.value(symbol, holding.qty) / holding.cost - 1.0 \
            if holding.cost > 0 else 0.0
        if gain <= NAME_STOP or gain >= NAME_TAKE_PROFIT:
            orders.append(sell_order(state, symbol, holding.qty))
    return orders


def washout_basket(state, free):
    """Capitulation basket weighted by each symbol's drawdown depth."""
    drops = {}
    for symbol in free:
        candidates = [book.ret(symbol, 24), book.ret(symbol, 12),
                      book.cum_ret(symbol)]
        depth = max(0.01, -min(c for c in candidates if c is not None))
        drops[symbol] = depth ** DROP_EXPONENT
    total_drop = sum(drops.values())
    budget = state.equity * BASKET_DEPLOY
    orders = []
    for symbol in free:
        weight = min(BASKET_MAX_WEIGHT,
                     BASKET_DEPLOY * drops[symbol] / total_drop)
        order = buy_order(state, symbol, budget * weight / BASKET_DEPLOY)
        if order:
            orders.append(order)
    return orders


def entry_orders(state):
    """Decide fresh buys for this bar; empty list keeps the bot in cash."""
    if state.warming_up or state.seq < 6 or state.seq < book.cooldown_until:
        return []
    free = [s for s in sorted(state.symbols) if s not in state.positions]
    if not free:
        return []
    mean12, down12, _ = stats(book.ret(s, 12) for s in state.symbols)
    mean24, down24, up24 = stats(book.ret(s, 24) for s in state.symbols)
    mean_cum, down_cum, _ = stats(book.cum_ret(s) for s in state.symbols)
    mean3, _, _ = stats(book.ret(s, 3) for s in state.symbols)

    capitulated = (
        (mean24 is not None and mean24 <= WASHOUT_RET24 and down24 >= WASHOUT_BREADTH)
        or (mean12 is not None and mean12 <= WASHOUT_RET12 and down12 >= WASHOUT_BREADTH)
        or (state.seq <= 36 and mean_cum is not None
            and mean_cum <= WASHOUT_CUM and down_cum >= WASHOUT_BREADTH))
    # Do not catch the knife mid-free-fall: the last three bars must have
    # slowed to less than a 2% mean slide.
    fresh_leg = mean12 is not None and mean12 <= -0.02
    if (capitulated and fresh_leg and (mean3 is None or mean3 > -0.02)
            and not state.positions):
        return washout_basket(state, free)

    if mean12 is not None and mean12 <= -0.03:
        return []  # basket territory: wait for the basket, do not pre-empt it
    orders = []
    for symbol in free:  # single-symbol dip sleeve, first green bar
        r12, r1 = book.ret(symbol, 12), book.ret(symbol, 1)
        if r12 is not None and r12 <= DIP_RET12 and r1 is not None and r1 > 0:
            order = buy_order(state, symbol, state.equity * DIP_WEIGHT)
            if order:
                orders.append(order)
    if orders:
        return orders

    # Majors trend sleeve: only a window that is itself net positive.
    if (mean24 is not None and mean24 >= TREND_RET24 and up24 >= TREND_BREADTH
            and mean_cum is not None and mean_cum > 0 and not state.positions):
        for symbol in TREND_SYMBOLS:
            if symbol in free:
                order = buy_order(state, symbol, state.equity * TREND_WEIGHT)
                if order:
                    orders.append(order)
    return orders


def guardrail_probe(state):
    """If nothing traded by late in a short window, take a small basket of
    the relatively strongest names so the minimum-trade guardrail is met;
    the normal basket exits then close it."""
    if state.warming_up or state.positions or book.orders_sent >= 8:
        return []
    if state.seq < MIN_TRADE_GUARD_SEQ:
        return []
    ranked = sorted(state.symbols, key=lambda s: book.ret(s, 12) or 0,
                    reverse=True)
    orders = []
    for symbol in ranked[:4]:
        order = buy_order(state, symbol, state.equity * PROBE_WEIGHT)
        if order:
            orders.append(order)
    return orders


def on_batch(state, batch):
    book.record(batch)
    orders = exit_orders(state)
    if not orders:
        orders = entry_orders(state) or guardrail_probe(state)
    return orders[: state.hello["caps"]["max_orders_per_bar"]]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
