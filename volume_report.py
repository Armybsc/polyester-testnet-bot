#!/usr/bin/env python3
"""volume_report.py — sum today's trading volume (filled orders) per pair."""

import asyncio
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import polyrest  # noqa: E402

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT  # noqa: E402

log = lambda *a: print("[volume]", *a, flush=True)


async def main():
    async with AsyncPolyester(
        environment=POLYESTER_TESTNET_ENVIRONMENT,
        api_key_id=os.environ.get("POLYESTER_API_KEY_ID") or "",
        api_private_key=os.environ.get("POLYESTER_API_PRIVATE_KEY") or "",
    ) as client:
        await client.wait_for_catalogs()
        cfg = await client.market_data.get_spot_config()
        asset_map = {}
        for a in cfg.raw.get("assets", []):
            try:
                asset_map[int(a["ledgerId"])] = str(a["asset"]).upper()
            except Exception:
                continue

        hist = await client.orders.list_history(limit=500)
        orders = getattr(hist, "orders", None) or hist
        days_back = int(os.environ.get("DAYS_BACK", "0"))
        target = datetime.now(timezone.utc) - timedelta(days=days_back)
        today_utc = target.strftime("%Y-%m-%d")
        per_pair = defaultdict(Decimal)
        fills_count = defaultdict(int)
        for o in orders:
            sym = str(getattr(o, "symbol", "") or "")
            ts = getattr(o, "created_ts_ns", None) or getattr(o, "updated_ts_ns", None) or 0
            if ts:
                dt = datetime.fromtimestamp(int(ts) / 1e9, tz=timezone.utc)
                if dt.strftime("%Y-%m-%d") != today_utc:
                    continue
            status = str(getattr(o, "status", "")).upper()
            filled = getattr(o, "filled_base_qty", None) or getattr(o, "filledQty", None)
            if filled is None:
                continue
            from polyester.types.money import AssetAmount  # noqa
            try:
                filled_d = Decimal(str(filled)) if not hasattr(filled, "as_decimal") else filled.as_decimal()
            except Exception:
                continue
            if filled_d <= 0 or "CANCE" in status:
                # partially-filled cancels still count their filled part
                pass
            avg = getattr(o, "avg_fill_price", None) or getattr(o, "average_price", None) or getattr(o, "price", None)
            side_legs = 2 if False else 1
            if avg is not None:
                try:
                    price = Decimal(str(avg)) if not hasattr(avg, "as_decimal") else avg.as_decimal()
                except Exception:
                    price = None
                if price is not None:
                    per_pair[sym] += filled_d * price
                    fills_count[sym] += 1
        total = sum(per_pair.values(), Decimal(0))
        log(f"volume today (UTC {today_utc}, includes fills from all sessions):")
        for sym, v in sorted(per_pair.items()):
            log(f"  {sym}: {v:.2f} USDT ({fills_count[sym]} orders)")
        log(f"TOTAL: {total:.2f} USDT notional")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
