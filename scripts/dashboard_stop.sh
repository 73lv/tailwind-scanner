#!/usr/bin/env bash
cd "$(dirname "$0")/.." || exit 1
[ -f data/dashboard.pid ] && kill "$(cat data/dashboard.pid)" && echo "stopped" && rm -f data/dashboard.pid || echo "not running"
