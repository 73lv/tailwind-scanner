#!/usr/bin/env bash
# Regenerate docs/screenshots/ from the running dashboard (needs Chrome + Pillow).
# Usage: scripts/screenshots.sh <token address for the drawer shot>
cd "$(dirname "$0")/.." || exit 1
B=http://127.0.0.1:8787; C="/usr/bin/google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars --virtual-time-budget=10000"
shot(){ $C --window-size="$2" --screenshot="/tmp/tw_$1.png" "$B/$3" >/dev/null 2>&1; }
shot narr   1400,1500 "#tab=narratives"
shot tok    1400,1250 "#tab=tokens"
shot tokhi  1400,900  "#tab=tokens&chip=trending"
shot drawer 1400,1500 "#tab=tokens&t=${1:?token}"
shot alerts 1400,1500 "#tab=alerts"
shot paper  1400,1300 "#tab=paper"
shot mob    420,1500  "#tab=tokens"
shot watch  1400,700  "#tab=watchlist"
echo "raw captures in /tmp/tw_*.png"
