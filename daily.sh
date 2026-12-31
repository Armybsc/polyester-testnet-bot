#!/usr/bin/env bash
# Daily routine: claim faucet (09:00 WIB), then one trading session.
set -u
cd "$(dirname "$0")"
source .venv/bin/activate
mkdir -p logs
echo "=== $(date -Iseconds) claim ==="
python claim.py >> logs/claim.log 2>&1
echo "=== $(date -Iseconds) trade ==="
MAX_MINUTES="${TRADE_MAX_MINUTES:-45}" MAX_TRIPS="${TRADE_MAX_TRIPS:-20}" python trade.py >> logs/trade.log 2>&1
echo "=== $(date -Iseconds) done ==="
