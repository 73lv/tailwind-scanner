#!/usr/bin/env bash
# Secret-scan, then push main using the gh CLI credential helper (no stored credentials).
cd "$(dirname "$0")/.." || exit 1
python3 scripts/secret_scan.py || { echo "ABORT: key found (or not set) - not pushing"; exit 1; }
git -c credential.helper='!gh auth git-credential' push origin main
