"""Object-to-object shot matching - what a colourist does, instead of statistics.

Matching the colour STATISTICS of two frames (sep / mkl / idt, and every
example-based method built on them) fails even between two shots of one set: a
lamp that fills 1% of the wide shot and 10% of the close-up must not turn a
forehead red so that the percentages agree. On 52 pairs of real same-scene
shots with a known answer (tests/eval_scene.py) that engine was hardly better
than doing nothing (an error of 3.8 against 4.1), worse than it in 45 of 100
cases, and it moved pairs that already matched by 3.7.

Here the wall is compared with the wall and the face with the face:

  1. DINOv2-S (Meta, Apache-2.0) describes every 14-pixel patch of both frames
     by WHAT it shows. It runs in plain NumPy (`_vit`), like everything here: no
     AI framework to install, and the same answer on every machine. (OpenCV's own
     DNN module ran it in 5.0 and refused it in 5.1.)
  2. Each patch finds the patches of the other frame that show the same thing,
     which gives "this colour should become that colour" for hundreds of places,
     each with a similarity.
  3. A small network (0.5M weights, trained on public photographs, plain NumPy
     here) reads those pairs and answers with ten colourist controls: exposure,
     white balance, lift, gamma, saturation. It looks three times, each time at
     what is still different, and says how large an error it expects.
  4. The same ten controls are also fitted directly to the most reliable pairs
     (`_fit`). On shots that are alike the two err in different ways: their mean
     beats either one, and how far apart they are says how sure the answer is.
     On unlike shots only the network is asked. A correction as small as the
     method's own error fades out: shots that match are left alone.

The result is a smooth grade by construction: ten numbers cannot paint a
blotch. And because they are controls, every one can be trimmed afterwards.
"""
from __future__ import annotations
import hashlib
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np

_DIR = Path(__file__).resolve().parent / "models"
_DINO = _DIR / "dinov2_small_fp16.npz"
_HEAD = _DIR / "shotmatch.npz"
_LOCK = threading.Lock()          # loading only: the maths below shares nothing
_net = _head = None
_LUMA = np.array([0.2126, 0.7152, 0.0722])
_M1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566],
                [0.0883024619, 0.2817188376, 0.6299787005]])
_M2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099],
                [0.0259040371, 0.7827717662, -0.8086757660]])

# exposure, warm-cool, green-magenta, lift (all, warm-cool, green-magenta),
# gamma (all, two channel trims), saturation - and one "unit" of each
CONTROLS = ("exposure", "temperature", "tint", "lift", "lift_temperature", "lift_tint",
            "gamma", "gamma_temperature", "gamma_tint", "saturation")
UNIT = np.array([.40, .12, .08, .09, .02, .015, .30, .05, .04, .30])


def available() -> bool:
    return _DINO.exists() and _HEAD.exists()


def oklab(enc: np.ndarray) -> np.ndarray:
    e = np.clip(enc, 0.0, 1.25)
    lin = np.where(e <= 0.04045, e / 12.92, ((np.maximum(e, 1e-4) + 0.055) / 1.055) ** 2.4)
    return np.cbrt(np.maximum(lin @ _M1.T, 1e-7)) @ _M2.T


def apply_controls(u: np.ndarray, x: np.ndarray, top: float = 1.25) -> np.ndarray:
    """The ten controls `u` (in units) on encoded RGB `x` (..., 3)."""
    e, a, b, l0, la, lb, g0, ga, gb, s = np.asarray(u, dtype=np.float64) * UNIT
    gain = np.exp([e + a, e + b, e - a - b])
    lift = np.array([l0 + la, l0 + lb, l0 - la - lb])
    gam = np.exp([g0 + ga, g0 + gb, g0 - ga - gb])
    y = np.maximum(x * gain + lift * (1.0 - x), 1e-4 if top <= 1.25 else 1e-7) ** gam
    luma = (y @ _LUMA)[..., None]
    return np.clip(luma + (y - luma) * np.exp(s), 0.0, top)


# ---------------------------------------------------------------- the frames
# How many patches a frame is read in. More is clearer and slower: on the recovery
# benchmark 1200 patches left about an eighth less error than 620.
TOKENS = 1200
_NOISE = 1.5            # Oklab x100: a correction this small is halved (see solve)


def _load():
    global _net, _head
    with _LOCK:
        if _head is None:
            with np.load(_DINO) as z:
                _net = {k: z[k].astype(np.float32) for k in z.files}
            with np.load(_HEAD) as z:
                _head = {k: z[k].astype(np.float32) for k in z.files}
    return _net, _head


def _spread(work, n: int, parts: int = 6) -> None:
    """work(slice) over 0..n on the free cores. exp and erf run on one core in
    NumPy / SciPy and were 80% of the time the vision model takes; the matrix
    products do so on Windows (see __init__.py)."""
    step = -(-n // parts)
    list(_CORES.map(work, [slice(k, k + step) for k in range(0, n, step)]))


def _vit(patches: np.ndarray, pos: np.ndarray, N: dict) -> np.ndarray:
    """DINOv2 ViT-S/14: (n, 588) normalised patches -> (n, 768), the tokens of
    blocks 9 and 12, each of unit length."""
    from scipy.special import erf

    def norm(x, k):
        m = x.mean(-1, keepdims=True)
        d = x - m
        return d / np.sqrt((d * d).mean(-1, keepdims=True) + 1e-6) * N[k + ".w"] + N[k + ".b"]

    def attend(part):                   # some of the six heads
        b = q[part] @ k[part].transpose(0, 2, 1) * np.float32(0.125)
        b -= b.max(-1, keepdims=True)
        np.exp(b, out=b)
        b /= b.sum(-1, keepdims=True)
        heads[part] = b @ v[part]

    def gelu(part):
        b = h[part]
        b *= 0.5 * (1 + erf(b * np.float32(0.70710678)))
    t = np.concatenate([N["cls"], patches @ N["patch.w"] + N["patch.b"]]) + pos
    n, out = len(t), []
    heads = np.empty((6, n, 64), np.float32)
    for i in range(12):
        q, k, v = (norm(t, f"{i}.n1") @ N[f"{i}.qkv.w"] + N[f"{i}.qkv.b"]).reshape(n, 3, 6, 64).transpose(1, 2, 0, 3)
        _spread(attend, 6)
        t = t + (heads.transpose(1, 0, 2).reshape(n, 384) @ N[f"{i}.o.w"] + N[f"{i}.o.b"]) * N[f"{i}.s1"]
        h = norm(t, f"{i}.n2") @ N[f"{i}.f1.w"] + N[f"{i}.f1.b"]
        _spread(gelu, n)
        t = t + (h @ N[f"{i}.f2.w"] + N[f"{i}.f2.b"]) * N[f"{i}.s2"]
        if i in (8, 11):
            f = t[1:]
            out.append(f / np.sqrt((f * f).sum(-1, keepdims=True)))
    return np.concatenate(out, -1) * np.float32(0.70710678)


def _pos(P: np.ndarray, gh: int, gw: int) -> np.ndarray:
    """DINOv2's 37 x 37 position grid, resized (bicubic) to this frame's grid."""
    import cv2
    cls, g = P[:1], P[1:].reshape(37, 37, -1)
    out = np.empty((gh, gw, g.shape[-1]), np.float32)
    for k in range(0, g.shape[-1], 4):
        out[..., k:k + 4] = cv2.resize(g[..., k:k + 4], (gw, gh), interpolation=cv2.INTER_CUBIC).reshape(gh, gw, -1)
    return np.concatenate([cls, out.reshape(gh * gw, -1)])


_CORES = ThreadPoolExecutor(max(2, min(6, (os.cpu_count() or 4) - 1)), thread_name_prefix="scene")
_SEEN: dict = {}            # the last few frames looked at: a reference is used for clip after clip


def look_at(img: np.ndarray, tokens: int = TOKENS) -> dict:
    """What every patch of an encoded frame shows, its mean colour, how mixed it is."""
    import cv2
    h, w = img.shape[:2]
    gw = max(8, int(round(np.sqrt(tokens * w / h))))
    gh = max(8, int(round(gw * h / w)))
    small = cv2.resize(np.ascontiguousarray(np.clip(img, 0, 1), dtype=np.float32), (gw * 14, gh * 14), interpolation=cv2.INTER_AREA)
    key = (gh, gw, hashlib.blake2b(small, digest_size=16).digest())
    hit = _SEEN.pop(key, None)
    if hit is not None:
        _SEEN[key] = hit                    # most recently used last
        return hit
    N = _load()[0]
    x = (small - np.float32([0.485, 0.456, 0.406])) / np.float32([0.229, 0.224, 0.225])
    x = x.reshape(gh, 14, gw, 14, 3).transpose(0, 2, 4, 1, 3).reshape(gh * gw, 588)       # channel, row, column
    f = _vit(x, _pos(N["pos"], gh, gw), N)
    p = small.reshape(gh, 14, gw, 14, 3).transpose(0, 2, 1, 3, 4).reshape(gh * gw, 196, 3)
    _SEEN[key] = out = {"f": f, "c": p.mean(1), "s": p.std(1).mean(-1), "grid": (gh, gw)}
    while len(_SEEN) > 12:
        _SEEN.pop(next(iter(_SEEN)), None)
    return out


# --------------------------------------------------------------- the network
def _softmax(a):
    a = np.exp(a - a.max(-1, keepdims=True))
    return a / a.sum(-1, keepdims=True)


def _gelu(x):
    return 0.5 * x * (1 + np.tanh(0.7978845608 * (x + 0.044715 * x ** 3)))


def _pairs(ref: dict, tgt: dict, sim: np.ndarray, k: int = 4):
    """Colour pairs (now, wanted) with a weight each: similar patches count,
    mutual best matches count most, patches of mixed colour hardly."""
    def one(s, c, sd):
        ix = np.argpartition(-s, k, 1)[:, :k]
        v = np.take_along_axis(s, ix, 1)
        w = np.exp((v - v.max(1, keepdims=True)) / 0.04) / (1 + sd[ix] * 10)
        w /= w.sum(1, keepdims=True)
        return (c[ix] * w[..., None]).sum(1), v.max(1), ix[np.arange(len(ix)), v.argmax(1)]
    e1, m1, b1 = one(sim, ref["c"], ref["s"])
    e2, m2, b2 = one(sim.T, tgt["c"], tgt["s"])
    mutual = np.concatenate([b2[b1] == np.arange(len(b1)), b1[b2] == np.arange(len(b2))])
    mixed = np.concatenate([tgt["s"] + ref["s"][b1], ref["s"] + tgt["s"][b2]])
    w = np.clip((np.concatenate([m1, m2]) - 0.45) / 0.35, 0, 1) ** 2 * (0.35 + 0.65 * mutual) / (1 + mixed * 12)
    return np.concatenate([tgt["c"], e2]), np.concatenate([e1, ref["c"]]), w


def _fit(X: np.ndarray, Y: np.ndarray, w: np.ndarray):
    """The ten controls fitted to the pairs: robust (a wrong pair loses its say),
    pulled towards doing nothing, and every colour counts, not every patch - a
    wall must not outvote a face."""
    from scipy.optimize import least_squares
    if len(X) > 1000:
        i = np.argsort(-w)[:1000]
        X, Y, w = X[i], Y[i], w[i]
    _, inv, n = np.unique(np.floor(oklab(X) * [12, 30, 30]).astype(int), axis=0, return_inverse=True, return_counts=True)
    w = w / np.sqrt(n[inv.ravel()])
    w /= w.sum()
    want, u = oklab(Y) * 100, np.zeros(10)
    left = lambda v: oklab(apply_controls(v, X)) * 100 - want
    for _ in range(4):
        d = np.linalg.norm(left(u), axis=1)
        sw = (np.sqrt(w) / (1 + (d / max(2.5, 1.4826 * float(np.median(d)))) ** 2))[:, None]
        u = least_squares(lambda v: np.concatenate([(left(v) * sw).ravel(), v]), u, max_nfev=8).x
    return u


def _colourful(u: np.ndarray, X: np.ndarray, Y: np.ndarray, w: np.ndarray) -> np.ndarray:
    """`u` with its saturation set so that the pairs are as colourful as they
    should be. In dark or muted shots lost colour is a small distance, so both
    the network and the fit under-correct it; the eye does not (measured on
    shots with half their saturation: 0.65 of the true colour without this,
    0.87 with it)."""
    amount = lambda c: np.sqrt((w * (oklab(c)[:, 1:] ** 2).sum(1)).sum() / w.sum()) + 0.01
    u = np.array(u, dtype=np.float64)
    for _ in range(2):
        u[9] += np.clip(np.log(amount(Y) / amount(apply_controls(u, X))), -0.8, 0.8) / UNIT[9]
        u[9] = np.clip(u[9], -0.9 / UNIT[9], 0.9 / UNIT[9])          # 0.4 .. 2.5 times
    return u


def _run(ref: dict, tgt: dict, sim: np.ndarray):
    H = _load()[1]
    lin = lambda n, x: x @ H[n + ".weight"].T + H[n + ".bias"]

    def norm(n, x):
        m = x.mean(-1, keepdims=True)
        return (x - m) / np.sqrt(((x - m) ** 2).mean(-1, keepdims=True) + 1e-5) * H[n + ".weight"] + H[n + ".bias"]

    def att(n, x, c, heads=4):
        q, k, v = (lin(f"{n}.{a}", b).reshape(-1, heads, x.shape[-1] // heads).transpose(1, 0, 2)
                   for a, b in (("q", norm(n + ".nq", x)), ("k", norm(n + ".nk", c)), ("v", norm(n + ".nk", c))))
        o = _softmax(q @ k.transpose(0, 2, 1) / np.sqrt(q.shape[-1])) @ v
        return x + lin(n + ".o", o.transpose(1, 0, 2).reshape(x.shape))
    mlp = lambda n, x: x + lin(n + ".b", _gelu(lin(n + ".a", norm(n + ".n", x))))

    K = 4

    def best(s):
        ix = np.argpartition(-s, K, 1)[:, :K]
        v = np.take_along_axis(s, ix, 1)
        o = np.argsort(-v, 1)
        return np.take_along_axis(ix, o, 1), np.take_along_axis(v, o, 1)
    (ix, vx), (ir, vr) = best(sim), best(sim.T)
    tau = float(np.exp(H["tau"]))
    wx, wr = _softmax(vx * tau), _softmax(vr * tau)
    cr, ex = oklab(ref["c"]), oklab((ref["c"][ix] * wx[..., None]).sum(1))
    sx, sr = (ref["s"][ix] * wx).sum(1), (tgt["s"][ir] * wr).sum(1)
    zx, zr = tgt["f"] @ H["proj"], ref["f"] @ H["proj"]

    def side(a, b, v, sa, sb, z):
        top = v[:, :1]
        return np.concatenate([a * 2, b * 2, (b - a) * 8, top * 4 - 2, (top - v[:, -1:]) * 10, sa[:, None] * 8, sb[:, None] * 8,
                               top > .7, top > .5, np.ones_like(top), np.sqrt((a[:, 1:] ** 2).sum(-1, keepdims=True)) * 5, z * 7], -1).astype(np.float32)
    u, blocks = np.zeros(10), sum(k.startswith("ca.") and k.endswith(".q.weight") for k in H)
    for _ in range(int(H["iters"])):
        c = apply_controls(u, tgt["c"])
        er = oklab((c[ir] * wr[..., None]).sum(1))
        t = np.concatenate([lin("inp", side(oklab(c), ex, vx, tgt["s"], sx, zx)) + H["typ"][0],
                            lin("inp", side(er, cr, vr, sr, ref["s"], zr)) + H["typ"][1]])
        t = mlp("tok", t)
        x = H["lat"] + lin("th", u.astype(np.float32)[None])
        for k in range(blocks):
            x = att(f"ca.{k}", x, t)
            x = mlp(f"ml.{k}", att(f"sa.{k}", x, x))
        h = lin("h2", _gelu(lin("h1", norm("hn", x).mean(0, keepdims=True))))[0]
        u = u + h[:10].astype(np.float64)
    return u, float(np.exp(h[10])), float(np.mean(vx[:, 0])), float(np.mean(vr[:, 0]))


def _pool(L: list) -> dict:
    """The patches of the frames of one clip, as one set."""
    return {k: np.concatenate([x[k] for x in L]) for k in ("f", "c", "s")} if len(L) > 1 else L[0]


def solve(target, reference) -> dict:
    """The grade that makes `target` sit next to `reference` (encoded frames, or
    lists of frames of one clip).

    controls: the ten numbers; expected: the mean error (Oklab x100) the network
    expects to leave; likeness: 0..1, how much of the two frames shows the same
    things; apart: how far the network and the direct fit disagree; sure: 0..1,
    how much of the correction is made because of that; move: how large it was
    before that and before small ones are faded (all Oklab x100)."""
    target = target if isinstance(target, list) else [target]
    reference = reference if isinstance(reference, list) else [reference]
    if min(f.shape[0] * f.shape[1] for f in target + reference) < 64:
        return {"controls": np.zeros(10), "expected": 9.0, "apart": 9.0, "move": 0.0, "likeness": 0.0, "sure": 0.0}
    _load()
    with ThreadPoolExecutor(3) as ex:                   # NumPy lets go of the GIL in the big products
        seen = list(ex.map(look_at, reference[:3] + target[:3]))
    ref, tgt = _pool(seen[:len(reference[:3])]), _pool(seen[len(reference[:3]):])
    sim = tgt["f"] @ ref["f"].T
    u, exp, a, b = _run(ref, tgt, sim)
    like = float(np.clip((a + b) / 2, 0, 1))
    X, Y, w = _pairs(ref, tgt, sim)
    k, apart = w > 1e-3, 0.0
    # The black around a subject or an effect shows no change: it stays out of the averages.
    lit = tgt["c"].max(-1) > 0.03
    c = tgt["c"][lit] if lit.sum() >= 8 else tgt["c"]
    now = oklab(c)
    # The direct fit believes its pairs. Where the shots share little the pairs are
    # wrong (on unrelated photos it left 10.2, the network 3.6, doing nothing 5.7),
    # so it only gets a say as the two shots become alike.
    trust = float(np.clip((like - 0.55) / 0.10, 0, 1))
    if trust > 0 and k.sum() >= 20:
        X, Y, w = X[k], Y[k], w[k]
        v = _fit(X, Y, w)
        apart = float(np.linalg.norm(oklab(apply_controls(u, c)) - oklab(apply_controls(v, c)), axis=1).mean() * 100)
        u = u + trust * (v - u) / 2
        u = u + trust * (_colourful(u, X, Y, w) - u)
    # Two answers that contradict each other: the mean of a dark blue and a flat
    # orange kitchen is brown fog. Then at least one is wrong, nobody knows which,
    # and the clip is left as it is. (Of 199 pairs of similar photos 33 came out
    # with grey whites; 6 with this. The film exam did not lose anything.)
    sure = float(np.clip((10.0 - apart) / 5.0, 0, 1))
    grey = _bw(ref["c"], like) and not _bw(tgt["c"], 1.0)
    if grey:                                            # a black-and-white reference asks for black and white
        u, sure = np.array([u[0], 0, 0, u[3], 0, 0, u[6], 0, 0, 0]) * sure, 1.0
        u[9] = -8.0 / UNIT[9]
    # A correction no larger than the method's own error is as likely to hurt as
    # to help: it fades out, so shots that already match are left alone.
    # Differences in colour count twice, as they do for the eye.
    move = float(np.linalg.norm((oklab(apply_controls(u, c)) - now) * [1, 2, 2], axis=1).mean() * 100)
    u = u * sure * move ** 4 / (move ** 4 + _NOISE ** 4)
    # A clip a full stop off, or as flat as log, asks for a change of 4 to 11; two
    # stops for 20. That much is only done when both answers say so about shots that
    # show the same things: next to a wide shot of the field (likeness 0.66) a close-up
    # of backlit wheat came out nearly black. The same place has 0.75 and more.
    agree = float(np.clip((like - 0.70) / 0.10, 0, 1) * np.clip((3.5 - apart) / 1.5, 0, 1))
    most = 12 + 60 * agree
    change = lambda k: float(np.linalg.norm(oklab(apply_controls(u * k, c)) - now, axis=1).mean() * 100)
    if not grey and change(1.0) > most:
        lo, hi = 0.0, 1.0
        for _ in range(10):
            k = (lo + hi) / 2
            lo, hi = (k, hi) if change(k) < most else (lo, k)
        u, sure = u * lo, sure * lo
    return {"controls": u, "expected": exp, "apart": apart, "move": move, "likeness": like, "sure": sure}


def _bw(c: np.ndarray, like: float) -> bool:
    """A black-and-white picture, toned or not: its colour, if any, only follows
    its brightness. (Smoke or a title on black is grey too: next to a clip that
    shows something else it asks for nothing.)"""
    lab = oklab(c) * 100
    if like < 0.55 and (c.max(-1) < 0.03).mean() > 0.3 or np.hypot(lab[:, 1], lab[:, 2]).mean() > 6:
        return False
    L = (lab[:, 0] - lab[:, 0].mean()) / 50
    A = np.stack([np.ones_like(L), L, L * L], 1)
    left = lab[:, 1:] - A @ np.linalg.lstsq(A, lab[:, 1:], rcond=None)[0]
    return float(np.sqrt((left ** 2).sum(1).mean())) < 0.2


def confidence(sol: dict) -> str:
    """What the user is told about a solve(): high, medium or low. (On film: below
    2 it leaves an error of 1.0 on average, above it 1.9.)"""
    doubt = sol["expected"] + 0.5 * sol["apart"]
    return "low" if doubt >= 4.5 or sol["sure"] < 1 else "high" if doubt < 2.0 else "medium"


# --------------------------------------------- is it the very same picture?
def registered(a: np.ndarray, b: np.ndarray) -> float:
    """How exactly two frames lie on top of each other, whatever their grade
    (0..1). Local contrast is normalised away, so a graded copy of a frame
    scores ~0.95 and another shot of the same room ~0.1. Only frames that
    really register may be compared pixel by pixel; people used to be asked,
    and "same scene" means the same room to them, not the same pixels."""
    import cv2
    ha, wa = a.shape[:2]
    hb, wb = b.shape[:2]
    if min(ha, wa, hb, wb) < 16 or abs(np.log((wa / ha) / (wb / hb))) > 0.03:
        return 0.0
    w = 256
    h = max(16, int(round(w * ha / wa)))

    def norm(x):
        g = cv2.resize(np.ascontiguousarray(x, dtype=np.float32), (w, h), interpolation=cv2.INTER_AREA) @ _LUMA.astype(np.float32)
        d = g - cv2.GaussianBlur(g, (0, 0), 6)
        sd = np.sqrt(cv2.GaussianBlur(d * d, (0, 0), 6))
        return d / (sd + 0.004), sd
    (x, sx), (y, sy) = norm(a), norm(b)
    k = (sx > 0.006) & (sy > 0.006)             # flat areas say nothing
    if k.mean() < 0.05:
        return 0.0
    x, y = x[k], y[k]
    return float(np.clip((x * y).sum() / np.sqrt((x * x).sum() * (y * y).sum() + 1e-9), 0, 1))


# ------------------------------------------- log footage, seen as a picture
_KNEE = 0.72
_KNEE_LIN = ((_KNEE + 0.055) / 1.055) ** 2.4


def to_display(enc: np.ndarray, tf: str) -> np.ndarray:
    """A frame as it would look on a screen: what the vision model knows, and
    the space the controls work in. Log highlights are rolled off, not cut."""
    from . import colorspace as cs
    if cs.is_display_tf(tf):
        return np.asarray(enc)
    lin = np.maximum(np.nan_to_num(cs.decode(np.asarray(enc, dtype=np.float64), tf)), 0.0)
    v = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.maximum(lin, 1e-9) ** (1 / 2.4) - 0.055)
    return np.where(v > _KNEE, _KNEE + (1 - _KNEE) * (1 - np.exp(-(v - _KNEE) / (1 - _KNEE))), v)


def looks_finished(enc: np.ndarray, tf: str) -> bool:
    """A picture whose clip was called camera log and that cannot be. People match
    a log clip to a finished one, and there is one "Camera format" for both. Only
    what no log camera writes counts: real black (their black is grey, also when
    the file's video range has been stretched: S-Log3 then has it at 3.5%), pure
    white (their sensor is full before that) and strong colours. A finished clip
    with none of these can not be told, and is read as the format says."""
    import cv2
    from . import colorspace as cs
    if cs.is_display_tf(tf):
        return False
    e = np.ascontiguousarray(enc, dtype=np.float32)
    h, w = e.shape[:2]
    k = max(1, min(h, w) // 180)
    e = cv2.resize(e, (max(1, w // k), max(1, h // k)), interpolation=cv2.INTER_AREA)       # noise is no black
    black = (float(cs.encode(np.zeros(1), tf)[0]) * 1023 - 64) / 876
    lo, hi = e.min(-1), e.max(-1)
    return bool(max((hi < 0.6 * black).mean(), (lo > 0.985).mean(), (hi - lo > 0.65).mean()) > 0.01)


def keep_ends(x: np.ndarray, y: np.ndarray, white: float, black: float) -> np.ndarray:
    """`y`, the grade of `x`, with less of it at the very ends (0..1 each). A sky
    that is blown out holds nothing to reveal: pulled down with the rest it became
    a flat grey slab, so pure white goes half the way. And the black around a
    subject or an effect on black is no shadow: it stays black."""
    if white > 0:
        m = np.clip((x.min(-1, keepdims=True) - 0.8) / 0.2, 0, 1)
        y = y + 0.5 * white * m * m * (3 - 2 * m) * np.maximum(1 - y, 0)
    if black > 0:
        m = np.clip(1 - x.max(-1, keepdims=True) / 0.1, 0, 1)
        y = y * (1 - black * m * m * (3 - 2 * m))
    return y


def controls_lut(u: np.ndarray, tf: str = "sRGB", size: int = 65, trims: dict | None = None, white: float = 0.0, black: float = 0.0) -> np.ndarray:
    """The controls (and the user's own trims) as a size^3 LUT [r, g, b]."""
    ax = np.linspace(0.0, 1.0, size)
    grid = np.stack(np.meshgrid(ax, ax, ax, indexing="ij"), -1).reshape(-1, 3)
    return _through(grid, lambda x, top: apply_trims(keep_ends(x, apply_controls(u, x, max(top, 1.25)), white, black), trims, top), tf).reshape(size, size, size, 3)


def _through(enc: np.ndarray, f, tf: str) -> np.ndarray:
    """f(colours, the most it may return), which works on pictures, applied to frames in any camera format. What
    the round trip itself loses (codes below black) is given back, so doing
    nothing changes nothing."""
    from . import colorspace as cs
    if cs.is_display_tf(tf):
        return np.clip(f(enc, 1.0), 0.0, 1.0)
    # A log curve holds light far above what a screen shows. Those colours are
    # looked up at the brightest a screen shows well and carried on in proportion,
    # so a stop is a stop up there too. (Squeezed below white and back, as until
    # 2.0.1, the last hundredth of white was two stops wide: brighten a sunset and
    # the channels jumped over that cliff one by one, in red and yellow rings.)
    enc = np.asarray(enc, dtype=np.float64)
    lin = np.maximum(np.nan_to_num(cs.decode(enc, tf)), 0.0)
    k = np.minimum(1.0, _KNEE_LIN / np.maximum(lin.max(-1, keepdims=True), 1e-9))
    x = lin * k
    y = np.maximum(f(np.where(x <= 0.0031308, x * 12.92, 1.055 * np.maximum(x, 1e-9) ** (1 / 2.4) - 0.055), 4.0), 0.0)
    y = np.where(y <= 0.04045, y / 12.92, ((y + 0.055) / 1.055) ** 2.4) / k
    return np.clip(np.nan_to_num(cs.encode(y, tf) + (enc - cs.encode(lin, tf))), 0.0, 1.0)


TRIMS = ("exposure", "temperature", "tint", "contrast", "saturation")


def trim_lut(lut: np.ndarray, trims: dict | None, tf: str = "sRGB") -> np.ndarray:
    """The user's trims on top of any look."""
    if not any((trims or {}).get(k) for k in TRIMS):
        return lut
    return _through(np.asarray(lut, dtype=np.float64), lambda x, top: apply_trims(x, trims, top), tf)


def apply_trims(x: np.ndarray, trims: dict | None, top: float = 1.0) -> np.ndarray:
    t = {k: float(np.clip((trims or {}).get(k) or 0.0, -100, 100)) / 100.0 for k in TRIMS}
    if not any(t.values()):
        return np.clip(x, 0.0, top)
    x = np.clip(x, 0.0, max(top, 1.25))
    # exposure +-1 stop, warm-cool / green-magenta in linear light, contrast about middle grey
    lin = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
    lin = lin * np.exp2(t["exposure"]) * np.exp([0.30 * t["temperature"] + 0.08 * t["tint"], -0.16 * t["tint"], -0.30 * t["temperature"] + 0.08 * t["tint"]])
    y = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.maximum(lin, 1e-9) ** (1 / 2.4) - 0.055)
    if t["contrast"]:
        k = np.exp(0.5 * t["contrast"])
        y = np.where(y < 0.4, 0.4 * (np.maximum(y, 0) / 0.4) ** k, 1 - 0.6 * (np.maximum(1 - y, 0) / 0.6) ** k)
    luma = (y @ _LUMA)[..., None]
    return np.clip(luma + (y - luma) * (1.0 + t["saturation"]), 0.0, top)
