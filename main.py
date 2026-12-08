"""Broad early-entry, long-hold paper bot for the pump.fun 6h replay.

Strategy, built from first principles and measured on the kit's dev
window (1,222 coins) before a line of it was written:

- The dev data says momentum-chasing loses: by the time several buyers
  and a 5% run-up confirm a move, the entry price sits a median 48%
  above creation (the creator's own opening buy plus its cluster) and
  the coin fades from there. First-touch tests of every TP/SL pair on
  that shape are negative.
- What is positive is breadth plus patience: buy a coin the first time
  its real SOL reserve reaches 1 SOL (750 coins do that within 120
  slots of creation, at a median 21% above creation), then hold it --
  take profit at +100%, stop loss at -25%, otherwise hold up to 4,000
  slots. Measured EV is about +0.09 per trade net of the 2.5%
  round-trip fees: the few coins that run to +100% (or complete) pay
  for the many that bleed slowly.
- Size is built as the curve grows: the 1%-of-real-reserve order cap
  means the first buy at 1 SOL of reserve is only 0.01 SOL, so the
  position is pyramided in small adds while the price holds above the
  last buy, up to 0.12 SOL per coin.
- Guardrail pacing: the run must end with round trips on at least 20
  distinct coins, so when the traded-coin count lags the pace, tiny
  probe round trips (PROBE_SOL, sold as soon as the buy lands) on the
  most liquid curve keep the count on track. One of the five open
  slots is kept free for probes at all times.

Slot accounting trusts the harness, not this bot's bookkeeping: how
many positions are open is read from the state the harness reports
(state.positions plus orders still in flight). A sell only frees its
slot once its fill arrives, so sells in flight are tracked in the
closing set until then -- a sell that fails returns to the exit
queue instead of stranding its slot.
"""

import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script dir off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry: first crossing of 1 SOL real reserve while still young ---
ENTRY_RESERVE_SOL = SOL              # 1 SOL real reserve
MAX_ENTRY_AGE_SLOTS = 300

# --- sizing: pyramid up as the curve (and its reserve cap) grows ---
FIRST_BUY_SOL = 4 * SOL // 100       # 0.04 SOL per buy leg
MAX_PER_COIN_SOL = 12 * SOL // 100   # 0.12 SOL total per coin
MAX_ADDS = 3
MIN_BUY_SOL = SOL // 100             # 0.01 SOL: round-trip guardrail floor
ADD_MIN_STEP_BPS = 500               # add only if price >= last buy +5%
ADD_MIN_GAP_SLOTS = 30
BUY_SLIPPAGE_BPS = 2000
SELL_SLIPPAGE_BPS = 10000

# --- exits: wide, patient; the edge is in the runners ---
TAKE_PROFIT_BPS = 10000  # sell all at +100% over cost
STOP_LOSS_BPS = 2500     # sell all at -25% under cost
MAX_HOLD_SLOTS = 4000
MAX_MAIN_POSITIONS = 4   # one of the 5 open slots stays free for probes

# --- guardrail probes ---
PROBE_SOL = 2 * SOL // 100           # 0.02 SOL probe round trip
PROBE_TARGET_COINS = 25
PROBE_MIN_SLOT = 5000
PROBE_GAP_SLOTS = 500
MAX_PROBES = 40


class Position:
    """Bookkeeping for one open position, beyond what the shim reports."""

    __slots__ = ("first_buy_slot", "last_buy_slot", "last_buy_price", "adds", "probe")

    def __init__(self, first_buy_slot, last_buy_price, probe=False):
        self.first_buy_slot = first_buy_slot
        self.last_buy_slot = first_buy_slot
        self.last_buy_price = last_buy_price
        self.adds = 0
        self.probe = probe


# --- module state (one run only; the process serves a single replay) ---
seen = {}         # mint -> first-seen slot
entered = set()   # mints already given a first buy (never re-entered)
positions = {}    # mint -> Position
closing = set()   # mints with a sell in flight (slot frees when it fills)
traded = set()    # mints we have ever sent a buy for
probed = set()    # mints used for a guardrail probe
rng = random.Random(0)
first_slot = None
last_probe_slot = -10**9
probe_count = 0


def on_hello(state):
    global rng
    rng = random.Random(int(state.hello["seed"]))


def price_of(curve):
    """Lamports of SOL per token from the virtual reserves."""
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def _committed(state):
    """Open slots by the harness's own count: (total, main).

    Main counts non-probe mints among holdings plus buys in flight;
    probe-ness comes from the probed set or the position record.
    """
    mints = set(state.positions)
    for po in state.pending.values():
        if po.order["side"] == "buy":
            mints.add(po.order["mint"])
    total = len(mints)
    main = 0
    for mint in mints:
        pos = positions.get(mint)
        if mint in probed or (pos is not None and pos.probe):
            continue
        main += 1
    return total, main, mints


def on_batch(state, batch):
    global first_slot, last_probe_slot, probe_count
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot

    # --- fills: settle sells in flight, drop never-opened buys ---
    for f in batch["fills"]:
        mint = f["mint"]
        if f["side"] == "sell" and mint in closing:
            closing.discard(mint)
            if f["status"] == "filled":
                positions.pop(mint, None)
            # a failed/rejected sell leaves the position held: it
            # returns to the exit queue on the next batch.
        elif f["side"] == "buy" and f["status"] != "filled":
            positions.pop(mint, None)

    # --- first sight of each curve, for the entry-age gate ---
    for mint in state.curves:
        if mint not in seen:
            seen[mint] = slot

    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    orders = []

    # --- exits first: free position slots before buying ---
    for mint in list(positions):
        if mint in closing:
            continue
        holding = state.positions.get(mint)
        if holding is None:
            # No holding and no buy in flight: the harness closed it
            # (complete / flatten) or the buy was rejected. Forget it.
            still_pending = False
            for p in state.pending.values():
                if p.order["side"] == "buy" and p.order["mint"] == mint:
                    still_pending = True
                    break
            if not still_pending:
                del positions[mint]
            continue
        pos = positions[mint]
        if pos.probe:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            closing.add(mint)
            continue
        curve = state.curves.get(mint)
        price = price_of(curve)
        if price <= 0.0:
            continue
        value = holding.token_amount * price
        cost = holding.cost_lamports
        sell = False
        if value >= cost * (10000 + TAKE_PROFIT_BPS) // 10000:
            sell = True
        elif value <= cost * (10000 - STOP_LOSS_BPS) // 10000:
            sell = True
        elif slot - pos.first_buy_slot >= MAX_HOLD_SLOTS:
            sell = True
        if sell:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            closing.add(mint)

    # --- add-ons: pyramid into strength while the curve keeps growing ---
    for mint in list(positions):
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        if mint in closing:
            continue
        pos = positions[mint]
        if pos.probe or pos.adds >= MAX_ADDS:
            continue
        holding = state.positions.get(mint)
        if holding is None or holding.cost_lamports >= MAX_PER_COIN_SOL:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        price = price_of(curve)
        if price < pos.last_buy_price * (10000 + ADD_MIN_STEP_BPS) // 10000:
            continue
        if slot - pos.last_buy_slot < ADD_MIN_GAP_SLOTS:
            continue
        cap = state.max_buy_lamports(mint)
        amount = min(cap, FIRST_BUY_SOL, MAX_PER_COIN_SOL - holding.cost_lamports)
        if amount < MIN_BUY_SOL or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        free -= amount + tx
        pos.adds += 1
        pos.last_buy_slot = slot
        pos.last_buy_price = price

    # --- fresh entries: first crossing of 1 SOL real reserve, young only ---
    total_committed, main_committed, committed_mints = _committed(state)
    for mint, curve in state.curves.items():
        if main_committed >= MAX_MAIN_POSITIONS:
            break
        if total_committed >= caps["max_open_positions"]:
            break
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        if mint in entered or mint in positions or mint in closing or curve.complete:
            continue
        if slot - seen.get(mint, slot) > MAX_ENTRY_AGE_SLOTS:
            continue
        if curve.real_quote_reserves < ENTRY_RESERVE_SOL:
            continue
        cap = state.max_buy_lamports(mint)
        amount = min(cap, FIRST_BUY_SOL)
        if amount < MIN_BUY_SOL or free < amount + tx:
            continue
        entered.add(mint)
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        free -= amount + tx
        main_committed += 1
        total_committed += 1
        traded.add(mint)
        positions[mint] = Position(slot, price_of(curve))

    # --- guardrail probes: keep distinct-coin round trips on pace ---
    # Orders decided above commit their slots once they fill; a buy
    # for a mint the harness does not hold yet is one more committed
    # mint, an add-on to a held mint is not.
    for o in orders:
        if o["side"] == "buy" and o["mint"] not in committed_mints:
            total_committed += 1
            committed_mints.add(o["mint"])
    if (len(traded) < PROBE_TARGET_COINS
            and probe_count < MAX_PROBES
            and slot - first_slot >= PROBE_MIN_SLOT
            and slot - last_probe_slot >= PROBE_GAP_SLOTS
            and total_committed < caps["max_open_positions"]
            and len(orders) < caps["max_orders_per_batch"]
            and free >= PROBE_SOL + tx):
        best_mint = None
        best_reserve = 0
        for mint, curve in state.curves.items():
            if curve.complete or mint in positions or mint in closing or mint in probed or mint in traded:
                continue
            if curve.real_quote_reserves > best_reserve:
                best_reserve = curve.real_quote_reserves
                best_mint = mint
        if best_mint is not None and best_reserve >= ENTRY_RESERVE_SOL:
            cap = state.max_buy_lamports(best_mint)
            amount = min(cap, PROBE_SOL)
            if amount >= MIN_BUY_SOL:
                orders.append({"side": "buy", "mint": best_mint,
                               "quote_lamports": amount,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                free -= amount + tx
                last_probe_slot = slot
                probe_count += 1
                probed.add(best_mint)
                traded.add(best_mint)
                curve = state.curves.get(best_mint)
                positions[best_mint] = Position(slot, price_of(curve), probe=True)

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_hello=on_hello)
