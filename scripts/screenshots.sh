#!/usr/bin/env bash
# Regenerate docs/screenshots/ from the running dashboard (needs Chrome + Pillow). Usage: scripts/screenshots.sh <token address for 03>
cd "$(dirname "$0")/.." || exit 1
B=http://127.0.0.1:8787; C="/usr/bin/google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars --virtual-time-budget=9000"
$C --window-size=1500,3200 --screenshot=/tmp/tw_full.png "$B/" >/dev/null 2>&1
$C --window-size=1500,2900 --screenshot=/tmp/tw_tok.png "$B/#t=${1:?token}" >/dev/null 2>&1
$C --window-size=1500,1300 --screenshot=/tmp/tw_led.png "$B/?only=ledger" >/dev/null 2>&1
echo "raw captures in /tmp/tw_full.png /tmp/tw_tok.png /tmp/tw_led.png - crop with PIL into docs/screenshots/"
