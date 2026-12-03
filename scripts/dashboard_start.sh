#!/usr/bin/env bash
# Start the Tailwind dashboard in the background: http://127.0.0.1:8787  (stop: scripts/dashboard_stop.sh)
cd "$(dirname "$0")/.." || exit 1
if [ -f data/dashboard.pid ] && kill -0 "$(cat data/dashboard.pid)" 2>/dev/null; then echo "already running pid $(cat data/dashboard.pid)"; exit 0; fi
ALERTS_ENABLED=${ALERTS_ENABLED:-true} ALERTS_DRY_RUN=${ALERTS_DRY_RUN:-true} setsid nohup python3 -u dashboard.py --port "${PORT:-8787}" >> data/dashboard.log 2>&1 < /dev/null &
echo $! > data/dashboard.pid; sleep 1; echo "dashboard pid $(cat data/dashboard.pid) on http://127.0.0.1:${PORT:-8787}"
