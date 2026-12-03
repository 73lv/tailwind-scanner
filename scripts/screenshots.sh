#!/usr/bin/env bash
# Regenerate the four README screenshots in docs/screenshots/ from the running dashboard (needs Chrome + Pillow for the crops).
# Usage: scripts/screenshots.sh <token address for the detail shot>
cd "$(dirname "$0")/.." || exit 1
B=http://127.0.0.1:8787; C="/usr/bin/google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars --virtual-time-budget=10000"
shot(){ $C --window-size="$2" --screenshot="docs/screenshots/$1.png" "$B/$3" >/dev/null 2>&1; }
mkdir -p docs/screenshots
shot 01-home      1000,1180 ""
shot 02-coin-detail 640,1900 "#t=${1:?token}"
python3 - <<PY
from PIL import Image
f="docs/screenshots/02-coin-detail.png"; im=Image.open(f).convert("RGB"); w,h=im.size; px=im.load(); last=0; BG=px[w-5,h-5]
for y in range(h-1,-1,-1):
    if any(sum(abs(a-b) for a,b in zip(px[x,y],BG))>40 for x in range(70,w-40,3)): last=y; break
im.crop((0,0,w,min(h,max(600,last+24)))).save(f)
PY
shot 03-alert-preview 900,1000 "#v=alerts"
shot 04-mobile    420,1150  ""
shot 05-dark-mode 1000,1180 "?theme=dark"
shot 06-get-alerts 900,900 "#v=getalerts"
echo "screenshots written to docs/screenshots/"
