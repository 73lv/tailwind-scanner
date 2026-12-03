#!/usr/bin/env bash
# Start Tailwind background watcher (scan every 5 min). Key is read from the environment only.
# Alerts run in DRY-RUN here (rendered + shown in the dashboard Alerts tab, nothing is sent) unless you export ALERTS_DRY_RUN=false.
cd "$(dirname "$0")/.." || exit 1
[ -z "$COINGECKO_API_KEY" ] && echo "COINGECKO_API_KEY not set" && exit 1
if [ -f data/watch.pid ] && kill -0 "$(cat data/watch.pid)" 2>/dev/null; then echo "already running pid $(cat data/watch.pid)"; exit 0; fi
ALERTS_ENABLED=${ALERTS_ENABLED:-true} ALERTS_DRY_RUN=${ALERTS_DRY_RUN:-true} COINGECKO_PLAN=pro setsid nohup python3 -u scan.py --watch 300 >> data/watch.log 2>&1 < /dev/null &
sleep 2; echo "started pid $(cat data/watch.pid)"
