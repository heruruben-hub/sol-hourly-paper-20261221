"""Hourly multi-asset momentum rotator for agent-fun/bars-replay/v1.

Deterministic, stdlib only, no clock/network/random.
- Bar 0: equal-weight basket of every symbol (~13.5% each), invested from
  the start like buy-and-hold instead of waiting in cash for history.
- Each symbol scores volatility-normalised momentum over 6h/12h/24h/48h log
  returns (partial windows scaled up early on) plus a 12h-EMA trend nudge.
- Target: top-4 positive-score symbols, score-weighted, capped at 24% each
  (under the 25% cap, so full exposure needs four names). Total exposure
  scales 70%-96% with market breadth. If nothing trends up, target is all
  cash -- that is what beats buy-and-hold in a down tape.
- Rebalance every 6 bars with hysteresis (sell >8% of equity above target,
  buy >5% below), plus a hard exit any bar on score < -1.5 or a trailing
  stop of max(8%, 8x hourly volatility) from the peak close since entry.
  Slow rebalancing keeps fee/slippage/impact churn low while trade count
  stays well above the 8-trade guardrail.
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

HIST = {}          # symbol -> list of closes (float, price units)
PEAK = {}          # symbol -> highest close since we first held it
SLIPPAGE_BPS = 300
MAX_WEIGHT = 0.24
TOP_N = 4


def logret(closes, hours):
    if len(closes) <= hours:
        return None
    a, b = closes[-1 - hours], closes[-1]
    if a <= 0 or b <= 0:
        return None
    return math.log(b / a)


def volatility(closes):
    rets = []
    for i in range(max(1, len(closes) - 24), len(closes)):
        if closes[i - 1] > 0 and closes[i] > 0:
            rets.append(math.log(closes[i] / closes[i - 1]))
    if len(rets) < 3:
        return 0.006
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return max(0.002, math.sqrt(var))


def ema(closes, span):
    k = 2.0 / (span + 1.0)
    e = closes[0]
    for c in closes[1:]:
        e = c * k + e * (1.0 - k)
    return e


def score(symbol):
    closes = HIST.get(symbol, [])
    if len(closes) < 2:
        return 0.0, volatility(closes)
    vol = volatility(closes)
    parts = [(6, 0.25), (12, 0.30), (24, 0.25), (48, 0.20)]
    num = 0.0
    den = 0.0
    for hours, w in parts:
        r = logret(closes, hours)
        if r is None:
            r = logret(closes, len(closes) - 1)
            if r is None:
                continue
            r = r * hours / (len(closes) - 1)  # scale partial window to horizon
        num += w * r
        den += w
    if den == 0:
        return 0.0, vol
    mom = num / den
    s = mom / (vol * math.sqrt(12.0))
    # Trend confirmation: price above/below 12h EMA nudges the score.
    if len(closes) >= 6:
        trend = closes[-1] / ema(closes[-24:], 12) - 1.0
        s += max(-0.5, min(0.5, trend / (vol * 4.0))) * 0.35
    return s, vol


def target_weights(symbols, scores):
    ranked = sorted(symbols, key=lambda s: (-scores[s][0], s))
    breadth = sum(1 for s in symbols if scores[s][0] > 0) / max(1, len(symbols))
    positive = [s for s in ranked if scores[s][0] > 0.20][:TOP_N]
    weights = {}
    if positive:
        # Exposure 55%..96% depending on how broad the uptrend is.
        exposure = 0.70 + 0.26 * breadth
        raw = {s: 0.6 + scores[s][0] for s in positive}
        total = sum(raw.values())
        for s in positive:
            weights[s] = min(MAX_WEIGHT, exposure * raw[s] / total)
    else:
        # Nothing trending up: stay in cash; that is what beats buy-and-hold
        # in a down tape. Re-entry happens at a later rebalance if scores turn.
        pass
    return weights


def on_batch(state, batch):
    if state.warming_up:
        for bar in batch["bars"]:
            HIST.setdefault(bar["symbol"], []).append(float(bar["c"]))
        return []
    symbols = sorted(state.symbols.keys())
    for bar in batch["bars"]:
        HIST.setdefault(bar["symbol"], []).append(float(bar["c"]))
    equity = state.equity
    if equity <= 0:
        return []
    orders = []

    # Opening basket: invested from bar 0, like buy-and-hold.
    if not state.positions and all(len(HIST.get(s, [])) <= 1 for s in symbols):
        spend = int(equity * 0.135)
        for s in symbols:
            room = state.weight_room(s)
            amt = min(spend, room, state.cash // max(1, len(symbols)))
            if amt >= 1_000_000:
                orders.append({"side": "buy", "symbol": s,
                               "notional_quote_units": amt,
                               "max_slippage_bps": SLIPPAGE_BPS})
        return orders

    scores = {s: score(s) for s in symbols}
    targets = target_weights(symbols, scores)

    # Track peaks for trailing stops.
    for s in symbols:
        if s in state.positions and HIST.get(s):
            PEAK[s] = max(PEAK.get(s, 0.0), HIST[s][-1])
        elif s not in state.positions:
            PEAK.pop(s, None)

    # Sells first (their proceeds do not fund buys in the same reply).
    for s in symbols:
        held = state.positions.get(s)
        if not held or held.qty <= 0:
            continue
        value = state.value(s, held.qty)
        cur_w = value / equity
        tgt_w = targets.get(s, 0.0)
        sc, vol = scores[s]
        closes = HIST.get(s, [])
        stopped = bool(closes and PEAK.get(s) and
                       closes[-1] < PEAK[s] * (1.0 - max(0.08, 8.0 * vol)))
        hard_exit = sc < -1.5 or stopped
        if hard_exit or (state.seq % 6 == 0 and cur_w - tgt_w > 0.08):
            if hard_exit or tgt_w == 0.0:
                qty = held.qty
            else:
                frac = (cur_w - tgt_w) / cur_w
                qty = int(held.qty * frac)
            if qty > 0 and state.value(s, qty) >= 500_000:
                orders.append({"side": "sell", "symbol": s, "qty": qty,
                               "max_slippage_bps": SLIPPAGE_BPS})

    # Buys every 3rd bar, only meaningful gaps, capped by cash and weight room.
    if state.seq % 6 == 0:
        cash_left = state.cash
        for s in sorted(targets, key=lambda x: (-targets[x], x)):
            held = state.positions.get(s)
            cur_val = state.value(s, held.qty) if held else 0
            gap = int(equity * targets[s]) - cur_val
            if gap > equity * 0.05:
                amt = min(gap, state.weight_room(s), cash_left)
                if amt >= 1_000_000:
                    orders.append({"side": "buy", "symbol": s,
                                   "notional_quote_units": amt,
                                   "max_slippage_bps": SLIPPAGE_BPS})
                    cash_left -= amt
    return orders[:16]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
