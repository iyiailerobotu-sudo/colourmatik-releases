"""Does a match run on this machine without taking the engine down?

Every stage runs in a process of its own, so a crash inside a maths library
(which no `except` can catch) is reported by stage, with the place it happened.
The Windows runner found one of these before 2.0.0 went out; the Mac uses other
libraries and never showed it.
    python tests/windows_match_test.py        (exit code 1 on failure)
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEAD = """
import faulthandler, sys, threading, time; faulthandler.enable(); sys.path.insert(0, r'%s')
import numpy as np
from tests.run_tests import _room
from colourmatik import scene as S
from colourmatik.match import look_lut, match_shots
a = _room(); b = np.clip(a[150:560, 380:1110] * np.float32([1.12, 1, .86]), 0, 1); S._load()
def on(n, f):
    bad = []
    def g():
        try: f()
        except BaseException as e: bad.append(repr(e))
    t = [threading.Thread(target=g) for _ in range(n)]; [x.start() for x in t]; [x.join() for x in t]
    assert not bad, bad
""" % ROOT
STAGES = {
    "one product": "x = a[..., 0]; (x @ x.T).sum(); np.linalg.svd(np.random.rand(50, 50))",
    "one look, main thread": "S.look_at(a)",
    "one look, another thread": "on(1, lambda: S.look_at(a))",
    "two looks at once": "on(1, lambda: None); t = [threading.Thread(target=S.look_at, args=(x,)) for x in (a, b)]; [x.start() for x in t]; [x.join() for x in t]",
    "the second look, main thread": "look_lut(b, a)",
    "the second look, another thread": "on(1, lambda: look_lut(b, a))",
    "solve, main thread": "S.solve(b, a)",
    "a match, main thread": "assert match_shots(b, a).method == 'scene'",
    "a match, another thread": "on(1, lambda: match_shots(b, a))",
    "three matches at once": "on(3, lambda: match_shots(b, a))",
}
VARIANTS = {"as shipped": {}, "one BLAS thread": {"OPENBLAS_NUM_THREADS": "1"}} if "--variants" in sys.argv else {"as shipped": {}}

if __name__ == "__main__":
    fails = 0
    for v, env in VARIANTS.items():
        for name, code in STAGES.items():
            try:
                r = subprocess.run([sys.executable, "-W", "ignore", "-c", HEAD + code], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=180, env={**os.environ, **env}, cwd=ROOT)
                rc, err = r.returncode, r.stderr
            except subprocess.TimeoutExpired:
                rc, err = "stuck", ""
            print(f"  [{'PASS' if rc == 0 else 'FAIL'}] {v}: {name}" + ("" if rc == 0 else f"   (exit {rc})"), flush=True)
            if rc != 0:
                fails += v == "as shipped"
                print("\n".join("      " + l for l in err.strip().splitlines()[-45:]), flush=True)
    print(f"FAILED: {fails}" if fails else "ALL MATCH CHECKS PASSED")
    sys.exit(1 if fails else 0)
