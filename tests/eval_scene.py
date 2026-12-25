"""The recovery benchmark: the only judge for changes to the matcher.

    .venv/bin/python -m tests.eval_scene PAIRS.txt [--old]

PAIRS.txt: one pair per line, two shots of ONE set that a colourist has already
matched:   reference_file@seconds | target_file@seconds
The target is given a known wrong grade and matched back to the reference; the
answer is the target as it was. Printed: the mean error left (Oklab x100) for
doing nothing, for the engine, and with --old for the 1.x statistics engine.
A matcher that does not clearly beat "nothing" makes pictures worse.

When 2.0 was built (52 pairs from two finished films, 6 wrong grades each):
nothing 4.09, the 1.9.0 engine 3.81 (worse than nothing in 45% of the cases),
scene matching 1.81 (worse than nothing in 14%).
The clips are the user's own work: test material, never training material.
"""
import sys
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from colourmatik import io as cmio, scene
from colourmatik.lut import apply_lut
from colourmatik.match import match, match_shots

_dec = lambda x: np.where(x <= .04045, x / 12.92, ((np.maximum(x, 1e-6) + .055) / 1.055) ** 2.4)
_enc = lambda x: np.where(x <= .0031308, x * 12.92, 1.055 * np.maximum(x, 1e-9) ** (1 / 2.4) - .055)
_gain = lambda *g: lambda x: _enc(np.clip(_dec(x) * np.array(g), 0, 1))
GRADES = {"none": lambda x: x, "warm": _gain(1.18, 1.0, .80), "cool": _gain(.84, 1.0, 1.20), "green": _gain(.95, 1.08, .95),
          "under": _gain(.5, .5, .5), "over": _gain(1.7, 1.7, 1.7), "flat": lambda x: .12 + .70 * x,
          "punch": lambda x: np.clip((np.clip(x, 1e-4, 1) / .42) ** 1.35 * .42, 0, 1)}


def error(a, b) -> float:
    s = max(1, a.shape[1] // 320)
    return float(np.linalg.norm(scene.oklab(a[::s, ::s]) - scene.oklab(b[::s, ::s]), axis=-1).mean() * 100)


def main() -> None:
    old = "--old" in sys.argv
    lines = [l.strip() for l in open([a for a in sys.argv[1:] if a != "--old"][0], encoding="utf-8") if "|" in l and not l.startswith("#")]

    def load(s):
        path, _, t = s.strip().rpartition("@")
        return cmio.load_any(path, t=float(t), frames=1, max_side=960).astype(np.float32)

    def one(line):
        ref, tgt = (load(s) for s in line.split("|"))
        out = []
        for name, g in GRADES.items():
            x = np.clip(g(tgt), 0, 1).astype(np.float32)
            row = [error(x, tgt), error(apply_lut(x, match_shots(x, ref, size=33).lut), tgt)]
            if old:
                row.append(error(apply_lut(x, match(x, ref, corresponded=False, size=33).lut), tgt))
            out.append(row)
        return out
    with ThreadPoolExecutor(3) as ex:
        E = np.array(list(ex.map(one, lines)))
    cols = ["nothing", "engine"] + (["1.x engine"] if old else [])
    print(f"{len(lines)} pairs".ljust(10) + "".join(c.rjust(12) for c in cols))
    for k, name in enumerate(GRADES):
        print(name.ljust(10) + "".join(f"{v:12.2f}" for v in E[:, k].mean(0)))
    print("MEAN".ljust(10) + "".join(f"{v:12.2f}" for v in E.mean((0, 1))))
    print(f"worse than doing nothing: {100 * float((E[:, 1:, 1] > E[:, 1:, 0]).mean()):.0f}% of the wrong grades")


if __name__ == "__main__":
    main()
