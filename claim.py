#!/usr/bin/env python3
"""claim.py — daily faucet claim for Polyester Testnet.

Rules (official):
 * 1 claim per ROOT ACCOUNT per UTC calendar day
 * Subaccounts have no faucet allowance — use a Main Account key
 * Root account must have X or Discord verified
 * Rewards land in the Trading balance

Usage:
  python claim.py            # claim if available
  python claim.py --status   # status only
Exit code: 0 = ok / nothing to do, 1 = needs operator action.
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import polyrest  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.path.join(ROOT, "state")
STATE = os.path.join(STATE_DIR, "claim-state.json")

QUIET = {"CLAIMED", "UNAVAILABLE", "PROCESSING", "PAYOUT_DELAYED"}
NEED_OPERATOR = {
    "SOCIAL_VERIFICATION_REQUIRED": "Root account has no verified X/Discord. Link one on the web UI, then retry.",
    "AUTH_API_KEY_ACCESS_DENIED": "API key policy lacks READ_DAILY_CLAIMS/CLAIM_DAILY_REWARD. API Keys -> FUNDING tab -> Main Account Data.",
    "AUTH_KEY_DISABLED": "API key disabled. Re-enable it on the API Keys page.",
    "AUTH_KEY_EXPIRED": "API key expired. Create a new one.",
    "AUTH_SIGNATURE_INVALID": "Wrong private key, or machine clock out of sync (use NTP).",
}


def load_state():
    try:
        return json.load(open(STATE))
    except Exception:
        return {}


def save_state(st):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE + ".tmp"
    json.dump(st, open(tmp, "w"), indent=1)
    os.replace(tmp, STATE)


def fmt_rewards(st):
    parts = []
    for r in (st.get("rewards") or []):
        code = r.get("assetCode") or r.get("asset_code") or "?"
        amt = r.get("amount")
        if amt is not None:
            parts.append(f"{amt} {code}")
    return ", ".join(parts) if parts else "(no reward data)"


def retry(fn, tries=3):
    last = None
    for i in range(tries):
        try:
            return fn()
        except polyrest.PolyError as e:
            if e.code in NEED_OPERATOR or e.status in (401, 403):
                raise
            last = e
            time.sleep(3 * (i + 1))
    raise last


def show_balances():
    try:
        from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT
        import asyncio

        async def _bal():
            async with AsyncPolyester(
                environment=POLYESTER_TESTNET_ENVIRONMENT,
                api_key_id=os.environ.get("POLYESTER_API_KEY_ID") or "",
                api_private_key=os.environ.get("POLYESTER_API_PRIVATE_KEY") or "",
            ) as c:
                b = await c.balances.list()
                return b
        out = asyncio.run(_bal())
        return str(out)[:300]
    except Exception as e:
        return f"(balances unavailable: {e})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true", help="status only, no claim")
    ap.add_argument("--force", action="store_true", help="ignore local state")
    args = ap.parse_args()

    st = load_state()

    try:
        s = retry(polyrest.daily_claim_status)
    except polyrest.PolyError as e:
        if e.code in NEED_OPERATOR:
            print(f"[claim] operator action needed: {NEED_OPERATOR[e.code]}")
            return 1
        print(f"[claim] failed to read status — HTTP {e.status} {e.code}: {str(e.detail)[:150]}")
        return 1

    state = str(s.get("state") or "").upper().replace("CLAIM_", "")
    reset_at = s.get("resetAt") or s.get("reset_at")
    rewards = fmt_rewards(s)

    if args.status:
        print(json.dumps({
            "state": state, "resetAt": reset_at, "rewards": rewards,
            "lastClaimUtc": st.get("lastClaimUtc"),
        }, indent=1, default=str))
        print(f"Balances: {show_balances()}")
        return 0

    if state in QUIET:
        print(f"[claim] nothing to claim — state {state}, reset {reset_at}")
        if state == "PAYOUT_DELAYED":
            print(f"  payout delayed ({s.get('payoutDelayReason') or '-'}), pays out automatically")
        if state == "CLAIMED":
            print(f"  today's rewards: {rewards}")
        return 0
    if state != "AVAILABLE":
        print(f"[claim] unknown state: {state} (not claiming)")
        return 1

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if st.get("lastClaimUtc") == today and not args.force:
        print(f"[claim] already claimed today per local state ({today})")
        return 0

    try:
        res = retry(polyrest.daily_claim_claim)
    except polyrest.PolyError as e:
        if e.code in NEED_OPERATOR:
            print(f"[claim] operator action needed: {NEED_OPERATOR[e.code]}")
            return 1
        if e.code == "CLAIM_UNAVAILABLE":
            print(f"[claim] no reward today (CLAIM_UNAVAILABLE) — do not retry, reset at {reset_at}")
            return 0
        if e.code in ("CLAIM_OUTCOME_UNKNOWN", "RATE_LIMIT_EXCEEDED", "CONFLICT"):
            print(f"[claim] outcome unknown ({e.code}) — DO NOT re-claim; check: python claim.py --status")
            return 1
        print(f"[claim] failed — {e.code or e.status}: {str(e.detail)[:150]}")
        return 1

    st["lastClaimUtc"] = today
    st["lastClaimAt"] = time.time()
    st["lastResetAt"] = str(reset_at)
    save_state(st)

    final = str(res.get("state") or "").upper().replace("CLAIM_", "")
    for _ in range(6):
        if final == "CLAIMED":
            break
        time.sleep(5)
        try:
            final = str(retry(polyrest.daily_claim_status).get("state") or "").upper().replace("CLAIM_", "")
        except Exception:
            break

    print(f"[claim] SUCCESS — {rewards}" + (f" · state {final}" if final else ""))
    print(f"  balances: {show_balances()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
