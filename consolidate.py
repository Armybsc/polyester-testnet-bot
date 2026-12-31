#!/usr/bin/env python3
"""consolidate.py — swap faucet rewards into USDT before trading.

Strategy:
  1. Read balances.
  2. For every non-USDT asset worth more than MIN_KEEP_USD:
     a. try dust_conversions (best price, no order book risk);
     b. fallback: market IOC sell via <ASSET>-USDT if that pair exists.
Prints a summary; exit 0 on success or nothing to do.
"""

import asyncio
import os
import sys
import uuid
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import polyrest  # noqa: E402  (loads .env, validates credentials early)

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT  # noqa: E402

MIN_KEEP_USD = Decimal(os.environ.get("MIN_KEEP_USD", "5"))
TARGET = "USDT"

log = lambda *a: print("[consolidate]", *a, flush=True)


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


async def get_balances(client, asset_map):
    bals = await client.balances.list()
    out = {}
    for b in bals.balances:
        code = asset_map.get(b.asset_id, f"asset{b.asset_id}")
        out[code] = Decimal(b.available or "0") / Decimal(10) ** 18
    return out


async def get_balances(client):
    bals = await client.balances.list()
    items = getattr(bals, "balances", None) or bals
    out = {}
    for b in items:
        code = str(getattr(b, "asset_code", None) or getattr(b, "assetCode", None) or getattr(b, "code", "")).upper()
        amt = getattr(b, "available", None)
        if amt is None:
            amt = getattr(b, "available_balance", None) or 0
        out[code] = qd(amt)
    return out


async def price_of(client, symbol):
    try:
        ob = await client.orderbook.get(symbol=symbol, depth=1)
        if ob.bids:
            return qd(ob.bids[0].price)
    except Exception:
        pass
    return None


async def main():
    async with AsyncPolyester(
        environment=POLYESTER_TESTNET_ENVIRONMENT,
        api_key_id=os.environ.get("POLYESTER_API_KEY_ID") or "",
        api_private_key=os.environ.get("POLYESTER_API_PRIVATE_KEY") or "",
    ) as client:
        await client.wait_for_catalogs()
        cfg = await client.market_data.get_spot_config()
        pairs = {p["symbol"]: p for p in cfg.raw["pairs"]}
        asset_map = {}
        for a in cfg.raw.get("assets", []):
            try:
                asset_map[int(a["asset"])] = str(a["name"]).upper()
            except Exception:
                continue
        asset_ids = {code: aid for aid, code in asset_map.items()}

        bals = await get_balances(client, asset_map)
        log("balances: " + ", ".join(f"{k}={v}" for k, v in sorted(bals.items())))

        # value each asset
        values = {}
        for code, amt in bals.items():
            if code == TARGET or amt <= 0:
                continue
            px = await price_of(client, f"{code}-USDT")
            if px is None:
                values[code] = None
            else:
                values[code] = amt * px

        converted = []
        skipped = []
        for code, val in values.items():
            amt = bals[code]
            if val is None:
                skipped.append(f"{code} (no {code}-USDT market)")
                continue
            if val < MIN_KEEP_USD:
                skipped.append(f"{code} (${val:.2f} < ${MIN_KEEP_USD})")
                continue

            aid = asset_ids.get(code)
            done = False
            if aid is not None:
                try:
                    tid = asset_ids.get(TARGET, 1)
                    q = await client.dust_conversions.quote(target_asset_id=int(tid), source_asset_ids=[int(aid)])
                    quote_id = getattr(q, "quote_id", None) or getattr(q, "id", None)
                    if quote_id:
                        res = await client.dust_conversions.convert(quote_id=str(quote_id), idempotency_key=str(uuid.uuid4()))
                        log(f"{code}: dust conversion {getattr(res, 'state', res)}")
                        done = True
                        converted.append(code)
                except Exception as e:
                    log(f"{code}: dust conversion unavailable ({str(e)[:120]}) — trying market sell")

            if not done and f"{code}-USDT" in pairs:
                pair = pairs[f"{code}-USDT"]
                if "DISABLED" in str(pair.get("status", "")):
                    skipped.append(f"{code} ({code}-USDT disabled)")
                    continue
                step = qd(pair.get("stepSize") or "1e-8")
                from decimal import ROUND_DOWN
                qty = amt.quantize(step, rounding=ROUND_DOWN)
                if qty <= 0:
                    skipped.append(f"{code} (qty below step)")
                    continue
                try:
                    await client.orders.create(
                        symbol=f"{code}-USDT", side="sell", order_type="market", tif="ioc", qty=str(qty),
                    )
                    log(f"{code}: sold {qty} via market IOC ({code}-USDT)")
                    converted.append(code)
                except Exception as e:
                    log(f"{code}: market sell failed: {str(e)[:160]}")
                    skipped.append(f"{code} (sell failed)")
            elif not done:
                skipped.append(f"{code} (no route)")

        final = await get_balances(client, asset_map)
        log(f"done. converted: {converted or 'none'} · skipped: {skipped or 'none'}")
        log("balances now: " + ", ".join(f"{k}={v}" for k, v in sorted(final.items())))
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
