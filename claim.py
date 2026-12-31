#!/usr/bin/env python3
"""claim.py — daily faucet claim for Polyester Testnet (official SDK).

Rules (official):
 * 1 claim per ROOT ACCOUNT per UTC calendar day
 * Subaccounts have no faucet allowance — use a Main Account key
 * Root account must have X or Discord verified
 * On claim error, reconcile via status first — never blindly retry
   (pattern from Patlot2b/polyester-testnet).

Usage:
  python claim.py            # claim if available
  python claim.py --status   # status only
Exit code: 0 = ok / nothing to do, 1 = needs operator action.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import polyrest  # noqa: E402  (loads .env, validates credentials early)

from polyester import (  # noqa: E402
    AsyncPolyester,
    POLYESTER_TESTNET_ENVIRONMENT,
    PolyesterError,
)

log = lambda *a: print("[claim]", *a, flush=True)


async def run(status_only: bool) -> int:
    async with AsyncPolyester(
        environment=POLYESTER_TESTNET_ENVIRONMENT,
        api_key_id=os.environ.get("POLYESTER_API_KEY_ID") or "",
        api_private_key=os.environ.get("POLYESTER_API_PRIVATE_KEY") or "",
    ) as client:
        st = await client.daily_claims.get_status()
        log(f"STATUS state={st.state} claim_id={st.claim_id or 'none'} reset_at={st.reset_at}")
        if status_only:
            return 0
        if str(st.state).lower() != "available":
            log("NO_CLAIM_NEEDED: reward is not currently available")
            return 0

        try:
            claim = await client.daily_claims.claim()
        except PolyesterError as exc:
            # A timeout may have happened after the server accepted the claim.
            latest = await client.daily_claims.get_status()
            log(f"CLAIM_REQUEST_ERROR {type(exc).__name__}: {exc}")
            log(f"  state_after_error={latest.state} claim_id={latest.claim_id or 'none'} reset_at={latest.reset_at}")
            if str(latest.state).lower() in ("claimed", "processing", "payout_delayed"):
                return 0
            return 1

        rewards = [f"{r.asset_code}:{r.amount}" for r in claim.rewards]
        log(f"SUCCESS state={claim.state} claim_id={claim.claim_id} rewards={','.join(rewards) or 'none'} "
            f"transfers={','.join(t.transfer_id for t in claim.transfers) or 'pending'} reset_at={claim.reset_at}")
        return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true", help="status only, no claim")
    args = ap.parse_args()
    import asyncio
    return asyncio.run(run(args.status))


if __name__ == "__main__":
    sys.exit(main())
