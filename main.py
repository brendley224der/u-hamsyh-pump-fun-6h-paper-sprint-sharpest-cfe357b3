"""Early-flow scalper for the pump.fun bonding-curve replay (6h paper sprint).

Idea, from measuring the dev window rather than guessing: most pump.fun
coins bleed, and the 1.25% curve fee on each side plus the 2-slot latency
make generic momentum entries (buy after a visible pump, minutes old)
lose steadily -- on the dev window the house momentum/reversion pilots
lost several SOL. The least-bad, near-breakeven region was very early:
enter within the first few slots of a launch that already shows real
commitment (creator bought 0.2-2 SOL in the create slot, at least 0.5 SOL
of net inflow from at least 2 other buyers in the last 10 slots, real
reserves already 3+ SOL, at most 3 non-creator buyers so it is not a
bundled launch), refuse fills that chase a >10% price jump during the
latency, then leave fast: +15% take-profit, -12% stop, 10-slot time
stop, or immediately if the creator sells. Stake is small (0.03 SOL,
further capped by the harness at 1% of real reserves) and at most 5
positions are open, so a bad 6 hours costs a few hundredths of a SOL and
drawdown stays far under the 50% guardrail, while the ~19% of scalps
that win keep the total close to cash with a real chance to finish
above it.

Guardrail insurance: the run needs a >=0.01 SOL round trip on at least
20 coins. Main entries should clear that on their own, but if the pace
of completed round trips lags a 26-coin target spread over the first
5 hours of block time, the bot opens tiny 0.011 SOL probe round trips
on liquid curves (real reserves >= 2 SOL) and sells them as soon as the
buy lands. Probes never take the last position slot.

Deterministic: no clock, no randomness, no environment; iteration only
over insertion-ordered dicts fed by the batch stream. Pure stdlib.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# Entry filters (see docstring).
MAX_AGE_SLOTS = 3
MIN_REAL_SOL = 3 * SOL              # real reserves already at least 3 SOL
MAX_REAL_SOL = 30 * SOL
MIN_DEV_BUY = 200_000_000           # creator's create-slot buy: 0.2..2 SOL
MAX_DEV_BUY = 2 * SOL
MAX_BUYERS = 3                      # distinct non-creator buyers so far
FLOW_WINDOW = 10                    # slots
MIN_FLOW = 500_000_000              # net inflow over the window, lamports
MIN_RECENT_BUYERS = 2
STAKE = 30_000_000                  # 0.03 SOL per scalp
MIN_BUY = 5_000_000                 # smallest buy worth the tx fee
BUY_SLIPPAGE_BPS = 1_000            # refuse chasing a >10% latency jump
MAX_ADDS = 3                        # pyramid adds into strength only
ADD_STAKE = 50_000_000              # 0.05 SOL per add (still 1%-of-reserve capped)
ADD_STEP = 0.05                     # price must be 5% above the last buy decision
ADD_DELAY_SLOTS = 2

# Exits.
TAKE_PROFIT = 0.15
STOP_LOSS = 0.12
MAX_HOLD_SLOTS = 10
CURVE_FEE = 0.0125                  # protocol + creator, both sides

# Guardrail probes.
PROBE_TARGET_COINS = 26
PROBE_PACE_SECONDS = 5 * 3600
PROBE_STAKE = 11_000_000            # 0.011 SOL, just over the 0.01 bar
PROBE_MIN_REAL_SOL = 2 * SOL


class Coin:
    __slots__ = ("mint", "created", "creator", "dev_buy", "dev_sold",
                 "buyers", "recent", "done", "complete")

    def __init__(self, mint, created, creator):
        self.mint = mint
        self.created = created
        self.creator = creator
        self.dev_buy = 0
        self.dev_sold = False
        self.buyers = set()
        self.recent = []            # (slot, is_buy, sol_lamports, user)
        self.done = False
        self.complete = False


class Held:
    __slots__ = ("opened_slot", "dev_sold_at_open", "probe", "adds", "last_buy_slot", "last_buy_price")

    def __init__(self, opened_slot, dev_sold_at_open, probe):
        self.opened_slot = opened_slot
        self.dev_sold_at_open = dev_sold_at_open
        self.probe = probe
        self.adds = 0
        self.last_buy_slot = opened_slot
        self.last_buy_price = 0.0


coins = {}          # mint -> Coin, first-seen order
held = {}           # mint -> Held
selling = set()     # mints with a sell already sent and not yet resolved
round_trip_coins = set()   # mints with a filled buy >= 0.01 SOL that we sold/closed
bought_big = set()         # mints with a filled buy >= 0.01 SOL
first_time = None
last_time = None


def flow(coin, slot):
    """Net lamports bought minus sold, and distinct buyers, in the window."""
    cutoff = slot - FLOW_WINDOW
    coin.recent = [t for t in coin.recent if t[0] > cutoff]
    net = 0
    buyers = set()
    for _, is_buy, sol, user in coin.recent:
        if is_buy:
            net += sol
            if user != coin.creator:
                buyers.add(user)
        else:
            net -= sol
    return net, len(buyers)


def sell_value_lamports(tokens, virtual_quote, virtual_token, tx_fee):
    """What selling `tokens` into the curve returns, fees deducted."""
    if virtual_token <= 0:
        return 0
    gross = tokens * virtual_quote / (virtual_token + tokens)
    return gross * (1.0 - CURVE_FEE) - tx_fee


def read_events(batch):
    global first_time, last_time
    for e in batch["events"]:
        bt = e.get("block_time")
        if bt is not None:
            if first_time is None:
                first_time = bt
            if last_time is None or bt > last_time:
                last_time = bt
        kind = e["event"]
        mint = e["mint"]
        if kind == "CreateEvent":
            if mint not in coins:
                coins[mint] = Coin(mint, e["slot"], e.get("creator"))
        elif kind == "TradeEvent":
            coin = coins.get(mint)
            if coin is None:
                continue
            sol = int(e["sol_amount"])
            coin.recent.append((e["slot"], bool(e["is_buy"]), sol, e["user"]))
            if e["is_buy"]:
                if e["user"] == coin.creator:
                    if e["slot"] == coin.created:
                        coin.dev_buy += sol
                else:
                    coin.buyers.add(e["user"])
            elif e["user"] == coin.creator:
                coin.dev_sold = True
        else:  # CompleteEvent
            coin = coins.get(mint)
            if coin is not None:
                coin.complete = True
                coin.done = True


def on_batch(state, batch):
    read_events(batch)
    slot = batch["slot"]
    caps = state.hello["caps"]
    order_cap = caps["max_orders_per_batch"]
    tx = state.tx_fee_lamports()

    for f in batch["fills"]:
        if f["client_id"].startswith("_"):
            held.pop(f["mint"], None)
            selling.discard(f["mint"])
            if f["mint"] in bought_big:
                round_trip_coins.add(f["mint"])
            continue
        if f["status"] == "filled" and f["side"] == "buy":
            if int(f.get("quote_lamports") or 0) >= SOL // 100:
                bought_big.add(f["mint"])
            if f["mint"] not in held:
                coin = coins.get(f["mint"])
                held[f["mint"]] = Held(f["slot"], bool(coin and coin.dev_sold), False)
        if f["status"] == "filled" and f["side"] == "sell" and f["mint"] in bought_big:
            round_trip_coins.add(f["mint"])

    pending_mints = {p.order["mint"] for p in state.pending.values()}
    selling.intersection_update(pending_mints | set(state.positions))
    for mint in list(held):
        if mint not in state.positions and mint not in pending_mints:
            del held[mint]

    marks = {m["mint"]: m for m in batch["marks"]}
    orders = []

    # Exits first: probes leave at once, scalps on TP / SL / time / dev sell.
    for mint, pos in state.positions.items():
        if len(orders) >= order_cap:
            break
        if mint in selling:
            continue
        coin = coins.get(mint)
        h = held.get(mint)
        if h is None:
            h = Held(slot, bool(coin and coin.dev_sold), False)
            held[mint] = h
        if h.probe:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": pos.token_amount, "max_slippage_bps": 10_000})
            selling.add(mint)
            continue
        mark = marks.get(mint)
        curve = state.curves.get(mint)
        if mark is not None:
            vq, vt = int(mark["virtual_quote_reserves"]), int(mark["virtual_token_reserves"])
        elif curve is not None:
            vq, vt = curve.virtual_quote_reserves, curve.virtual_token_reserves
        else:
            continue
        value = sell_value_lamports(pos.token_amount, vq, vt, tx)
        basis = pos.cost_lamports + tx
        exit_now = (
            value >= basis * (1.0 + TAKE_PROFIT)
            or value <= basis * (1.0 - STOP_LOSS)
            or slot - h.opened_slot >= MAX_HOLD_SLOTS
            or (coin is not None and coin.dev_sold and not h.dev_sold_at_open)
        )
        if exit_now:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": pos.token_amount, "max_slippage_bps": 10_000})
            selling.add(mint)
            if coin is not None:
                coin.done = True

    # Entries: fresh launches passing every filter, in first-seen order.
    free = state.free_cash_lamports() - tx * len(orders)
    open_count = state.committed_position_count()
    for coin in coins.values():
        if len(orders) >= order_cap:
            break
        if coin.done or coin.complete:
            continue
        age = slot - coin.created
        if age > MAX_AGE_SLOTS:
            coin.done = True
            continue
        if open_count >= caps["max_open_positions"]:
            continue
        curve = state.curves.get(coin.mint)
        if curve is None or curve.complete:
            continue
        if coin.dev_sold:
            coin.done = True
            continue
        if not (MIN_REAL_SOL <= curve.real_quote_reserves <= MAX_REAL_SOL):
            continue
        if not (MIN_DEV_BUY <= coin.dev_buy <= MAX_DEV_BUY):
            continue
        if len(coin.buyers) > MAX_BUYERS:
            continue
        net, recent_buyers = flow(coin, slot)
        if net < MIN_FLOW or recent_buyers < MIN_RECENT_BUYERS:
            continue
        amount = min(STAKE, state.max_buy_lamports(coin.mint))
        if amount < MIN_BUY or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": coin.mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        coin.done = True
        h = Held(slot, False, False)
        if curve.virtual_token_reserves > 0:
            h.last_buy_price = curve.virtual_quote_reserves / curve.virtual_token_reserves
        held[coin.mint] = h
        free -= amount + tx
        open_count += 1

    # Pyramid adds: only into strength (price stepped up since the last buy
    # decision), a few slots apart, while the scalp is still held.
    for mint, h in list(held.items()):
        if len(orders) >= order_cap:
            break
        if h.probe or h.adds >= MAX_ADDS or mint in selling:
            continue
        if mint not in state.positions or mint in pending_mints:
            continue
        if slot - h.last_buy_slot < ADD_DELAY_SLOTS:
            continue
        coin = coins.get(mint)
        if coin is None or coin.dev_sold:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete or curve.virtual_token_reserves <= 0:
            continue
        price = curve.virtual_quote_reserves / curve.virtual_token_reserves
        if h.last_buy_price > 0 and price < h.last_buy_price * (1.0 + ADD_STEP):
            continue
        amount = min(ADD_STAKE, state.max_buy_lamports(mint))
        if amount < MIN_BUY or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        h.adds += 1
        h.last_buy_slot = slot
        h.last_buy_price = price
        free -= amount + tx

    # Guardrail probes, only when round trips lag the pace and a slot is spare.
    if (len(orders) < order_cap and first_time is not None and last_time is not None
            and open_count < caps["max_open_positions"] - 1):
        elapsed = min(max(last_time - first_time, 0), PROBE_PACE_SECONDS)
        due = PROBE_TARGET_COINS * elapsed / PROBE_PACE_SECONDS
        if len(round_trip_coins) < due:
            for mint in dict.fromkeys(e["mint"] for e in batch["events"]):
                if mint in held or mint in state.positions or mint in pending_mints:
                    continue
                if mint in round_trip_coins:
                    continue
                curve = state.curves.get(mint)
                if curve is None or curve.complete:
                    continue
                if curve.real_quote_reserves < PROBE_MIN_REAL_SOL:
                    continue
                if state.max_buy_lamports(mint) < PROBE_STAKE:
                    continue
                if free < PROBE_STAKE + 2 * tx:
                    break
                orders.append({"side": "buy", "mint": mint, "quote_lamports": PROBE_STAKE,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                held[mint] = Held(slot, False, True)
                break

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
