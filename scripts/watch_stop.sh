#!/usr/bin/env bash
cd "$(dirname "$0")/.." || exit 1
[ -f data/watch.pid ] && kill "$(cat data/watch.pid)" && echo "stopped pid $(cat data/watch.pid)" || echo "not running"
