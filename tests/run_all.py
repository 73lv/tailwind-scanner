"""Run every tests/test_*.py file (stdlib only, no pytest needed)."""
import glob, os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
fails = 0
for f in sorted(glob.glob(os.path.join(here, "test_*.py"))):
    r = subprocess.run([sys.executable, f], capture_output=True, text=True)
    oks = [l for l in r.stdout.splitlines() if l.startswith("ok ")]
    print(f"{os.path.basename(f):<24} {'PASS' if r.returncode == 0 else 'FAIL'}  {len(oks)} tests")
    if r.returncode:
        fails += 1
        print(r.stderr[-1500:])
sys.exit(1 if fails else 0)
