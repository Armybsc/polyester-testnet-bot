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
            ts = int(getattr(o, "created_ts_ns", "") or 0)
            if ts:
                dt = datetime.fromtimestamp(ts / 1e9, tz=timezone.utc)
                if dt.strftime("%Y-%m-%d") != today_utc:
                    continue
            status = str(getattr(o, "status", "")).upper()
            cum = getattr(o, "cum_qty", None)
            if cum is None or str(cum) in ("", "0"):
                continue
            try:
                notional = o.cum_quote()
            except Exception:
                continue
            if notional is None:
                continue
            try:
                per_pair[sym] += Decimal(str(notional))
                fills_count[sym] += 1
            except Exception:
                continue
        total = sum(per_pair.values(), Decimal(0))
        log(f"volume today (UTC {today_utc}, includes fills from all sessions):")
        for sym, v in sorted(per_pair.items()):
            log(f"  {sym}: {v:.2f} USDT ({fills_count[sym]} orders)")
        log(f"TOTAL: {total:.2f} USDT notional")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
