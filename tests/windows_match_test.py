"""Does a match run on this machine without taking the engine down?

Every stage runs in a process of its own, so a crash inside a maths library
(which no `except` can catch) is reported by stage, with the place it happened.
The Windows runner found one of these before 2.0.0 went out; the Mac uses other
libraries and never showed it.
    python tests/windows_match_test.py        (exit code 1 on failure)
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEAD = """
import faulthandler, sys, threading, time; faulthandler.enable(); sys.path.insert(0, r'%s')
import colourmatik
import numpy as np
from tests.run_tests import _room
from colourmatik import scene as S
from colourmatik.match import look_lut, match_shots
a = _room(); b = np.clip(a[150:560, 380:1110] * np.float32([1.12, 1, .86]), 0, 1); S._load()
assert sys.platform == 'darwin' or __import__('os').environ['OPENBLAS_NUM_THREADS'] == '1'
def on(n, f):
    bad = []
    def g():
        try: f()
        except BaseException as e: bad.append(repr(e))
    t = [threading.Thread(target=g) for _ in range(n)]; [x.start() for x in t]; [x.join() for x in t]
    assert not bad, bad
""" % ROOT
STAGES = {
    "one look, main thread": "S.look_at(a)",
    "one look, another thread": "on(1, lambda: S.look_at(a))",
    "two looks at once": "on(1, lambda: None); t = [threading.Thread(target=S.look_at, args=(x,)) for x in (a, b)]; [x.start() for x in t]; [x.join() for x in t]",
    "the second look, main thread": "look_lut(b, a)",
    "the second look, another thread": "on(1, lambda: look_lut(b, a))",
    "solve, main thread": "S.solve(b, a)",
    "a match, main thread": "assert match_shots(b, a).method == 'scene'",
    "a match, another thread": "on(1, lambda: match_shots(b, a))",
    "three matches at once, five times": "[on(3, lambda: (S._SEEN.clear(), match_shots(b, a))) for _ in range(5)]",
    "how long a match takes": "match_shots(b, a); S._SEEN.clear(); t = time.time(); match_shots(b, a); print('%.2f s' % (time.time() - t))",
}
# the engine sits in the user's own folder, whatever their name is
ELSEWHERE = """
import sys; sys.path.insert(0, '.')
import colourmatik, numpy as np
from tests.run_tests import _room
from colourmatik import faces
from colourmatik.match import match_shots
a = _room(); b = np.clip(a[150:560, 380:1110] * np.float32([1.12, 1, .86]), 0, 1)
faces._detector(); assert match_shots(b, a).method == 'scene'; assert 'Ann' in colourmatik.__file__
"""


def elsewhere():
    d = Path(tempfile.mkdtemp()) / "\u015eevki & Ann (\u011f\u0131) \u041c\u043e\u0441\u043a\u0432\u0430"
    try:
        for name in ("colourmatik", "tests"):
            shutil.copytree(ROOT / name, d / name, ignore=shutil.ignore_patterns("__pycache__", "_out"))
        r = subprocess.run([sys.executable, "-W", "ignore", "-c", ELSEWHERE], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=180, cwd=d)
        print(f"  [{'PASS' if r.returncode == 0 else 'FAIL'}] a match and the face finder, from a folder with letters and signs in its name", flush=True)
        if r.returncode:
            print("\n".join("      " + l for l in r.stderr.strip().splitlines()[-25:]), flush=True)
        return r.returncode != 0
    finally:
        shutil.rmtree(d.parent, ignore_errors=True)


if __name__ == "__main__":
    fails = int(elsewhere())
    for name, code in STAGES.items():
        try:
            r = subprocess.run([sys.executable, "-W", "ignore", "-c", HEAD + code], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=180, cwd=ROOT)
            rc, out, err = r.returncode, r.stdout.strip(), r.stderr
        except subprocess.TimeoutExpired:
            rc, out, err = "stuck", "", ""
        print(f"  [{'PASS' if rc == 0 else 'FAIL'}] {name}   " + (out if rc == 0 else f"(exit {rc})"), flush=True)
        if rc != 0:
            fails += 1
            print("\n".join("      " + l for l in err.strip().splitlines()[-45:]), flush=True)
    print(f"FAILED: {fails}" if fails else "ALL MATCH CHECKS PASSED")
    sys.exit(1 if fails else 0)
