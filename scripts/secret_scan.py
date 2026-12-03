#!/usr/bin/env python3
"""Abort-before-push check: is the COINGECKO_API_KEY value anywhere in the working tree, staged files or git history?
Prints only file paths / commit ids, never the key. Exit 1 on any hit."""
import os, subprocess, sys
key = os.environ.get("COINGECKO_API_KEY", "")
if len(key) < 8:
    print("COINGECKO_API_KEY not set; nothing to scan for"); sys.exit(2)
root = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip() or "."
hits = []
for dp, dirs, files in os.walk(root):
    for f in files:
        p = os.path.join(dp, f)
        try:
            with open(p, "rb") as fh:
                if key.encode() in fh.read():
                    hits.append(os.path.relpath(p, root))
        except OSError:
            pass
revs = subprocess.run(["git", "rev-list", "--all"], capture_output=True, text=True, cwd=root).stdout.split()
hist = subprocess.run(["git", "grep", "-l", "-F", key] + revs, capture_output=True, text=True, cwd=root).stdout.split() if revs else []
staged = subprocess.run(["git", "diff", "--cached"], capture_output=True, text=True, cwd=root).stdout
if key in staged:
    hits.append("<staged diff>")
print(f"secret scan: tree/staged hits={hits or 'none'}; history hits={len(hist)} over {len(revs)} commits")
sys.exit(1 if hits or hist else 0)
