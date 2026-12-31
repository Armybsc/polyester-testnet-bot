#!/usr/bin/env python3
"""trade.py — maker round-trip volume trading for Polyester Testnet.

One trip = post-only limit BUY at best bid -> wait for fill ->
post-only limit SELL at best ask -> wait for fill.
Unfilled sell leg after FILL_TIMEOUT is released with a market IOC
(small cut) so no position is left hanging.

Env settings (all optional):
  TRADE_SYMBOL    pair to trade          (default ETH-USDT)
  TRIP_PCT        order = this share of USDT balance (default 0.125)
  TRIP_CAP_USD    max notional per order (default 500)
  TRIP_MIN_USD    min notional per order (default 40)
  MAX_TRIPS       trips per session      (default 20)
  MAX_MINUTES     session length         (default 30)
  FILL_TIMEOUT    seconds to wait per leg (default 75)
  GUARD_PCT       stop if USDT drops this far below session start (default 0.95)
  CASH_FLOOR      USDT never to spend    (default 50)
"""

import asyncio
import os
import sys
import time
from decimal import Decimal, ROUND_DOWN

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import polyrest  # noqa: E402  (loads .env, validates credentials)

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT  # noqa: E402

SYMBOL = os.environ.get("TRADE_SYMBOL", "")  # legacy single-pair override
SYMBOLS = [s.strip().upper() for s in os.environ.get("TRADE_SYMBOLS", SYMBOL or "BTC-USDT,ZEC-USDT,DOGE-USDT").split(",") if s.strip()]
TRIP_PCT = Decimal(os.environ.get("TRIP_PCT", "0.125"))
TRIP_CAP = Decimal(os.environ.get("TRIP_CAP_USD", "500"))
TRIP_MIN = Decimal(os.environ.get("TRIP_MIN_USD", "15"))
MAX_TRIPS = int(os.environ.get("MAX_TRIPS", "20"))
MAX_MINUTES = float(os.environ.get("MAX_MINUTES", "30"))
FILL_TIMEOUT = float(os.environ.get("FILL_TIMEOUT", "75"))
GUARD_PCT = Decimal(os.environ.get("GUARD_PCT", "0.95"))
CASH_FLOOR = Decimal(os.environ.get("CASH_FLOOR", "50"))

log = lambda *a: print(f"[trade {time.strftime('%H:%M:%S')}]", *a, flush=True)


def qd(v):
    if hasattr(v, "as_decimal"):
        try:
            return v.as_decimal()
        except Exception:
            pass
    if hasattr(v, "scaled") and hasattr(v, "scale"):
        return Decimal(int(v.scaled)) / (Decimal(10) ** int(v.scale))
    if hasattr(v, "amount") and not isinstance(v, Decimal):
        return qd(v.amount)
    return Decimal(str(v))


def to_amount(v):
    """Normalize AssetAmount/primitives to a plain Decimal."""
    return qd(v)


def fmt_qty(qty, step):
    if not step or step <= 0:
        return str(qty)
    return str(qd(qty).quantize(qd(step), rounding=ROUND_DOWN))


def fmt_price(price, tick):
    if not tick or tick <= 0:
        return str(price)
    return str(qd(price).quantize(qd(tick), rounding=ROUND_DOWN))


async def usdt_balance(client, asset_map=None):
    bals = await client.balances.list()
    total = Decimal(0)
    for b in bals.balances:
        code = (asset_map or {}).get(b.asset_id, "")
        if code == "USDT":
            total += Decimal(b.available or "0") / Decimal(10) ** 18
    return total


def asset_map_from_config(cfg):
    m = {}
    for a in cfg.raw.get("assets", []):
        try:
            m[int(a["ledgerId"])] = str(a["asset"]).upper()
        except Exception:
            continue
    return m


async def wait_fill(client, key, deadline_s):
    loop_deadline = time.time() + deadline_s
    while time.time() < loop_deadline:
        try:
            res = await client.orders.wait_for_order_trades_complete(key=key, timeout=5.0)
            order = getattr(res, "order", None)
            if order is not None:
                status = str(getattr(order, "status", "")).upper()
                filled = qd(getattr(order, "filled_base_qty", None) or getattr(order, "filledQty", 0) or 0)
                if filled > 0 and status in ("FILLED", "CLOSED", "DONE"):
                    return True
                if status in ("CANCELED", "CANCELLED", "REJECTED", "EXPIRED"):
                    return filled > 0
        except Exception:
            pass
        await asyncio.sleep(2)
    return False


async def one_trip(client, asset_map, symbol_id, tick, step, min_notional, trip_usd, SYMBOL=None):
    if SYMBOL is None:
        SYMBOL = os.environ.get("TRADE_SYMBOL", "BTC-USDT")
    ob = await client.orderbook.get(symbol=SYMBOL, depth=1)
    if not ob.bids or not ob.asks:
        log("empty orderbook, skipping")
        return False
    best_ask = qd(ob.asks[0].price)
    best_bid = qd(ob.bids[0].price)

    usdt = await usdt_balance(client, asset_map)
    if usdt <= CASH_FLOOR:
        log(f"USDT {usdt} below cash floor {CASH_FLOOR} — stopping")
        return False
    spend = min(trip_usd, usdt - CASH_FLOOR)
    if spend < TRIP_MIN:
        log(f"spend {spend} below minimum {TRIP_MIN} — stopping")
        return False
    # Buy slightly above ask so the marketable limit crosses and fills fast.
    qty = (spend / (best_ask * Decimal("1.001"))).quantize(Decimal("1e-8"), rounding=ROUND_DOWN)
    qty = qd(fmt_qty(qty, step))
    if qty <= 0:
        return False

    log(f"BUY post-only {qty} {SYMBOL} @~{fmt_price(best_bid, tick)} (~${spend:.2f})")
    buy_key = await maker_fill(client, SYMBOL, "buy", qty, tick, "bids")
    if buy_key is None:
        log(f"{SYMBOL}: maker buy unfilled — crossing with IOC to keep the round trip")
        try:
            await client.orders.create(symbol=SYMBOL, side="buy", order_type="market", tif="ioc", qty=str(qty))
        except Exception as e:
            log(f"buy IOC failed: {str(e)[:140]}")
            return False

    # Wait for the ledger to make the bought base available.
    code = SYMBOL.split("-")[0]
    deadline = time.time() + 20
    avail = Decimal(0)
    while time.time() < deadline:
        await asyncio.sleep(3)
        bals = await client.balances.list()
        for b in bals.balances:
            if asset_map.get(b.asset_id, "") == code:
                avail = Decimal(b.available or "0") / Decimal(10) ** 18
        if avail >= qty * Decimal("0.5"):
            break
    sell_qty = qd(fmt_qty(min(qty, avail), step))
    if sell_qty <= 0:
        log(f"{code}: bought but ledger never made it available — will reconcile")
        return False

    ob2 = await client.orderbook.get(symbol=SYMBOL, depth=1)
    log(f"SELL post-only {sell_qty} {SYMBOL} @~{fmt_price(qd(ob2.asks[0].price), tick)}")
    sell_key = await maker_fill(client, SYMBOL, "sell", sell_qty, tick, "asks")
    if sell_key is None:
        log(f"{SYMBOL}: maker sell unfilled — crossing with IOC to close the round trip")
        try:
            await client.orders.create(symbol=SYMBOL, side="sell", order_type="market", tif="ioc", qty=str(sell_qty))
        except Exception as e:
            log(f"sell IOC failed: {str(e)[:140]}")
            return False
    return True


async def maker_fill(client, SYMBOL, side, qty, tick, book_side, tries=4, wait_s=50):
    """Place post-only a few ticks inside the spread, requote on moves; None if unfilled."""
    from polyester.models import OrderId
    key = None
    for attempt in range(tries):
        ob = await client.orderbook.get(symbol=SYMBOL, depth=1)
        levels = getattr(ob, book_side, None)
        if not levels:
            await asyncio.sleep(3)
            continue
        bid = qd(ob.bids[0].price)
        ask = qd(ob.asks[0].price)
        mid = (bid + ask) / 2
        price = fmt_price(mid, tick)
        try:
            created = await client.orders.create(
                symbol=SYMBOL, side=side, order_type="limit", tif="gtc",
                qty=str(qty), price=price, post_only=True,
            )
            key = created.order_key if hasattr(created, "order_key") else OrderId(created.order_id)
        except Exception as e:
            log(f"{SYMBOL} {side} quote rejected: {str(e)[:140]}")
            await asyncio.sleep(3)
            continue
        filled = await wait_fill(client, key, wait_s)
        if filled:
            return key
        try:
            await client.orders.cancel(key=key, symbol=SYMBOL)
        except Exception:
            pass
        key = None
    return key


async def portfolio_value(client, asset_map, pairs_symbols):
    """USDT cash + market value of held assets; reads twice and takes the max
    to ride out ledger settlement races."""
    best = None
    for _ in range(2):
        total = None
        bals = await client.balances.list()
        for b in bals.balances:
            code = asset_map.get(b.asset_id, "")
            amt = Decimal(b.available or "0") / Decimal(10) ** 18
            if amt <= 0:
                continue
            if code == "USDT":
                total = (total or Decimal(0)) + amt
            elif f"{code}-USDT" in pairs_symbols:
                ob = await client.orderbook.get(symbol=f"{code}-USDT", depth=1)
                if ob.bids:
                    total = (total or Decimal(0)) + amt * qd(ob.bids[0].price)
        if total is not None:
            best = total if best is None else max(best, total)
        await asyncio.sleep(5)
    return best if best is not None else Decimal(0)


async def reconcile_positions(client, asset_map, symbols):
    """Sell any leftover base holdings (from a previous session) via market IOC."""
    bals = await client.balances.list()
    sold = []
    for b in bals.balances:
        code = asset_map.get(b.asset_id, "")
        if code == "USDT" or f"{code}-USDT" not in symbols:
            continue
        amt = Decimal(b.available or "0") / Decimal(10) ** 18
        if amt <= 0:
            continue
        step = qd(next(p for p in _cfg_pairs if p["symbol"] == f"{code}-USDT").get("stepSize") or "1e-8")
        qty = amt.quantize(step, rounding=ROUND_DOWN)
        if qty <= 0:
            continue
        try:
            await client.orders.create(
                symbol=f"{code}-USDT", side="sell", order_type="market", tif="ioc", qty=str(qty),
            )
            log(f"reconcile: sold leftover {qty} {code}")
            sold.append(code)
        except Exception as e:
            log(f"reconcile {code} failed: {str(e)[:150]}")
    return sold


async def main():
    async with AsyncPolyester(
        environment=POLYESTER_TESTNET_ENVIRONMENT,
        api_key_id=os.environ.get("POLYESTER_API_KEY_ID") or "",
        api_private_key=os.environ.get("POLYESTER_API_PRIVATE_KEY") or "",
    ) as client:
        await client.wait_for_catalogs()
        cfg = await client.market_data.get_spot_config()
        markets = {}
        for sym in SYMBOLS:
            pair = next((p for p in cfg.raw["pairs"] if p["symbol"] == sym), None)
            if not pair:
                print(f"pair {sym} not found — skipped"); continue
            status = pair.get("status", "")
            if "DISABLED" in str(status):
                print(f"pair {sym} disabled — skipped"); continue
            markets[sym] = {
                "symbol_id": pair.get("symbolId", pair.get("symbol_id")),
                "tick": qd(pair.get("tickSize") or 0),
                "step": qd(pair.get("stepSize") or 0),
                "min_notional": qd(pair.get("minNotionalQuote") or TRIP_MIN),
            }
            print(f"{sym}: tick={pair.get('tickSize')} step={pair.get('stepSize')} minNotional={pair.get('minNotionalQuote')}")
        if not markets:
            print("no tradable pairs"); return 1

        asset_map = asset_map_from_config(cfg)
        _cfg_pairs = cfg.raw["pairs"]
        symbols_set = set(markets)
        await reconcile_positions(client, asset_map, symbols_set)
        start_equity = await portfolio_value(client, asset_map, symbols_set)
        print(f"session start equity={start_equity} USDT")
        trips = 0
        session_end = time.time() + MAX_MINUTES * 60
        trip_usd = min(TRIP_CAP, max(TRIP_MIN, start_equity * TRIP_PCT))
        syms = list(markets)
        i = 0
        while trips < MAX_TRIPS and time.time() < session_end:
            now_equity = await portfolio_value(client, asset_map, symbols_set)
            if start_equity > 0 and now_equity < start_equity * GUARD_PCT:
                log(f"guard hit: equity {now_equity} < {start_equity * GUARD_PCT:.2f} — stopping")
                break
            sym = syms[i % len(syms)]
            i += 1
            m = markets[sym]
            try:
                ok = await one_trip(client, asset_map, m["symbol_id"], m["tick"], m["step"], m["min_notional"], trip_usd / len(syms), sym)
            except Exception as e:
                log(f"{sym} trip error: {e}")
                await asyncio.sleep(5)
                ok = False
            if ok:
                trips += 1
                await asyncio.sleep(10)  # let the ledger settle before measuring equity
            else:
                await asyncio.sleep(10)
        print(f"session done: {trips} trips")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
