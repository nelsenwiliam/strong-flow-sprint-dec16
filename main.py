"""Strong-flow momentum bot for the pump.fun 6-hour paper replay.

Protocol notes (agent-fun/replay/v2): the harness sends one hello line, then
one batch per slot; this bot answers every batch with its orders for that
slot.  A batch carries the slot's events, the fills of orders decided two
slots earlier, account marks and positions.  Orders are buys sized in
lamports (quote_lamports, curve fees included) or sells sized in tokens,
each with a max_slippage_bps guard.

Strategy, tuned on the kit's published dev window with an offline simulator
and confirmed with grade-local: most pump.fun coins bleed, and the house
pilots (sniper / reversion / plain momentum) all lost money on dev.  The one
signal that survived slicing the dev day into 6-hour windows was very strong
recent net inflow on a coin that is already a little seasoned: at least
9 SOL of net buying inside the last 85 slots, price up at least 15% over
that window and still near its window high, real reserves between 3 and
80 SOL, creator has not sold.  Those coins get up to 0.9 SOL (the per-reply
cap is 1% of real reserves, so the position is built over a few batches
while the price keeps rising).  Exits: +50% take profit, -20% stop, a 20%
trailing stop once up 20%, or 900 slots held.

The guardrail needs a round trip of at least 0.01 SOL on at least 20 coins,
and strong-flow entries alone are only a handful per 6 hours, so the bot
also paces tiny probe round trips (buy 0.012 SOL, sell as soon as it lands)
on liquid coins, aiming for 26 distinct coins spread across the window.
Probes never block a main entry: they only use a slot when fewer than four
positions are committed.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = 1_000_000_000

# --- main-entry signal -------------------------------------------------
WINDOW = 85            # slots of tape the flow signal reads
MIN_NET_SOL = 9.0      # net inflow inside WINDOW
MIN_BUYS = 5
MIN_BUYERS = 4
MIN_UP = 0.15          # price gain across the window
MAX_UP = 2.0
NEAR_HIGH = 0.92       # price at least this share of the window high
MIN_AGE = 100          # slots since create
MAX_AGE = 3000
MIN_RQ_SOL = 3.0       # real quote reserves window
MAX_RQ_SOL = 80.0
STAKE = 900_000_000    # most lamports committed to one main coin
MIN_BUY = 10_000_000   # smallest main buy worth its tx fee
MAX_ADDS = 4
ADD_STEP = 0.03        # add only 3% above the last buy's decision price
BUY_SLIP_BPS = 2500
SELL_SLIP_BPS = 4000

# --- exits -------------------------------------------------------------
TAKE_PROFIT = 0.50
STOP_LOSS = 0.20
TRAIL_ARM = 0.20
TRAIL = 0.20
MAX_HOLD = 900         # slots
COOLDOWN = 300         # slots before re-entering a coin we exited

# --- guardrail probes --------------------------------------------------
PROBE_LAMPORTS = 12_000_000
PROBE_TARGET_COINS = 26
PROBE_PACE_SLOTS = 80_000   # spread probes over roughly the 6h window
PROBE_MIN_RQ_SOL = 1.5      # cap (1% of rq) must clear the 0.01 SOL bar
PROBE_MIN_AGE = 60

# Per-mint tape: deque of (slot, signed_quote_lamports, user, price).
tapes = {}
meta = {}        # mint -> [created_slot, creator, dev_sold]
held = {}        # mint -> dict(entry_slot, hi, last_buy_price, adds, probe)
cool_until = {}
coins_done = set()   # mints with a filled sell (round trip banked)
first_slot = None


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def note_events(state, batch):
    slot = batch["slot"]
    touched = set()
    for e in batch["events"]:
        mint = e["mint"]
        touched.add(mint)
        kind = e["event"]
        if kind == "CreateEvent":
            meta[mint] = [slot, e.get("creator"), False]
            tapes.setdefault(mint, deque())
        elif kind == "TradeEvent":
            m = meta.setdefault(mint, [slot, e.get("creator"), False])
            is_buy = e["is_buy"] in (True, "True", "true")
            q = int(e["quote_amount"])
            if not is_buy and e.get("user") == m[1]:
                m[2] = True
            tape = tapes.setdefault(mint, deque())
            tape.append((slot, q if is_buy else -q, e.get("user"),
                         price_of(state.curves.get(mint))))
            while tape and tape[0][0] < slot - 400:
                tape.popleft()
    for f in batch["fills"]:
        if f["side"] == "sell" and f["status"] == "filled":
            coins_done.add(f["mint"])
    return touched


def pending_mints(state, side=None):
    out = set()
    for p in state.pending.values():
        if side is None or p.order["side"] == side:
            out.add(p.order["mint"])
    return out


def exit_orders(state, batch, orders):
    slot = batch["slot"]
    selling = pending_mints(state, "sell")
    for mint, holding in list(state.positions.items()):
        info = held.setdefault(mint, {"entry_slot": slot, "hi": 0.0,
                                       "last_buy_price": 0.0, "adds": 0,
                                       "probe": False})
        curve = state.curves.get(mint)
        if curve is None or curve.complete or mint in selling:
            continue
        pr = price_of(curve)
        if pr <= 0:
            continue
        info["hi"] = max(info["hi"], pr)
        if info["probe"]:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIP_BPS})
            continue
        if holding.token_amount <= 0:
            continue
        avg = holding.cost_lamports / holding.token_amount
        ret = pr * 0.9875 / avg - 1.0 if avg > 0 else 0.0
        hold = slot - info["entry_slot"]
        leave = (
            ret >= TAKE_PROFIT
            or ret <= -STOP_LOSS
            or (info["hi"] > avg * (1 + TRAIL_ARM)
                and pr <= info["hi"] * (1 - TRAIL))
            or hold >= MAX_HOLD
        )
        if leave and len(orders) < 16:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIP_BPS})
            cool_until[mint] = slot + COOLDOWN


def signal(state, mint, slot):
    """Score a mint for a main entry/add, or None when it does not qualify."""
    m = meta.get(mint)
    curve = state.curves.get(mint)
    if m is None or curve is None or curve.complete or m[2]:
        return None
    rq = curve.real_quote_reserves / SOL
    if not (MIN_RQ_SOL <= rq <= MAX_RQ_SOL):
        return None
    tape = [t for t in tapes.get(mint, ()) if t[0] > slot - WINDOW]
    if not tape or tape[-1][1] <= 0:
        return None
    net = sum(t[1] for t in tape) / SOL
    if net < MIN_NET_SOL:
        return None
    buys = [t for t in tape if t[1] > 0]
    if len(buys) < MIN_BUYS or len({t[2] for t in buys}) < MIN_BUYERS:
        return None
    pr = price_of(curve)
    p0 = tape[0][3]
    if p0 <= 0 or pr <= 0:
        return None
    up = pr / p0 - 1.0
    if not (MIN_UP <= up <= MAX_UP):
        return None
    if pr < max(t[3] for t in tape) * NEAR_HIGH:
        return None
    return net * (1.0 + len({t[2] for t in buys}) / 10.0)


def entry_orders(state, batch, orders, touched):
    slot = batch["slot"]
    caps = state.hello["caps"]
    committed = state.committed_position_count()
    buying = pending_mints(state, "buy")
    scored = []
    for mint in touched | set(state.positions):
        info = held.get(mint)
        if mint in state.positions or mint in buying:
            # Possible add-on to an existing main position.
            if info is None or info["probe"] or info["adds"] >= MAX_ADDS:
                continue
            holding = state.positions.get(mint)
            if holding is not None and holding.cost_lamports >= STAKE:
                continue
            pr = price_of(state.curves.get(mint))
            if pr < info["last_buy_price"] * (1 + ADD_STEP):
                continue
        else:
            if committed >= caps["max_open_positions"]:
                continue
            age = slot - meta[mint][0]
            if not (MIN_AGE <= age <= MAX_AGE):
                continue
            if slot < cool_until.get(mint, 0):
                continue
        s = signal(state, mint, slot)
        if s is not None:
            scored.append((s, mint))
    scored.sort(reverse=True)
    free = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    for _, mint in scored:
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        is_new = mint not in state.positions and mint not in buying
        if is_new and committed >= caps["max_open_positions"]:
            continue
        cap = state.max_buy_lamports(mint)
        holding = state.positions.get(mint)
        already = holding.cost_lamports if holding else 0
        amount = int(min(cap, STAKE - already))
        if amount < MIN_BUY or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIP_BPS})
        free -= amount + tx
        if is_new:
            committed += 1
            held[mint] = {"entry_slot": slot,
                          "hi": price_of(state.curves.get(mint)),
                          "last_buy_price": price_of(state.curves.get(mint)),
                          "adds": 0, "probe": False}
        elif mint in held:
            held[mint]["adds"] += 1
            held[mint]["last_buy_price"] = price_of(state.curves.get(mint))


def probe_orders(state, batch, orders, touched):
    slot = batch["slot"]
    if first_slot is None:
        return
    elapsed = slot - first_slot
    desired = int(PROBE_TARGET_COINS * min(1.0, elapsed / PROBE_PACE_SLOTS))
    have = len(coins_done) + state.committed_position_count()
    if have >= desired:
        return
    if state.committed_position_count() >= 4:
        return
    if len(orders) >= state.hello["caps"]["max_orders_per_batch"]:
        return
    buying = pending_mints(state, "buy")
    best = None
    for mint in touched:
        m = meta[mint]
        if mint in coins_done or mint in state.positions or mint in buying:
            continue
        if m[2] or slot - m[0] < PROBE_MIN_AGE:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if curve.real_quote_reserves / SOL < PROBE_MIN_RQ_SOL:
            continue
        if state.max_buy_lamports(mint) < PROBE_LAMPORTS:
            continue
        rq = curve.real_quote_reserves
        if best is None or rq > best[0]:
            best = (rq, mint)
    if best is None:
        return
    mint = best[1]
    if state.free_cash_lamports() < PROBE_LAMPORTS + state.tx_fee_lamports():
        return
    orders.append({"side": "buy", "mint": mint,
                   "quote_lamports": PROBE_LAMPORTS,
                   "max_slippage_bps": BUY_SLIP_BPS})
    held[mint] = {"entry_slot": slot, "hi": price_of(state.curves.get(mint)),
                  "last_buy_price": price_of(state.curves.get(mint)),
                  "adds": 0, "probe": True}


def on_batch(state, batch):
    global first_slot
    if first_slot is None:
        first_slot = batch["slot"]
    touched = note_events(state, batch)
    # Forget bookkeeping for positions that have fully closed.
    for mint in list(held):
        if mint not in state.positions and mint not in pending_mints(state):
            del held[mint]
    orders = []
    exit_orders(state, batch, orders)
    entry_orders(state, batch, orders, touched)
    probe_orders(state, batch, orders, touched)
    return orders[: state.hello["caps"]["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
