"""Ground-truth accuracy + LUT-correctness tests for colourMatik.

Run:  ./.venv/bin/python -m tests.run_tests
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np
import colour

from colourmatik.colorspace import decode, encode
from colourmatik.match import match, format_report
from colourmatik.lut import build_lut, write_cube, apply_lut
from colourmatik import transforms as tf_mod
from tests import synth

OUT = Path(__file__).parent / "_out"
OUT.mkdir(exist_ok=True)
FAILS = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print(f"  [{tag}] {name}   {detail}")
    if not cond:
        FAILS.append(name)


def save(name, enc):
    from PIL import Image
    Image.fromarray((np.clip(enc, 0, 1) * 255 + 0.5).astype("uint8")).save(OUT / name)


def test_accuracy():
    print("\n=== 1. Ground-truth colour-match accuracy ===")
    ref = synth.build_reference()
    save("reference.png", ref)

    cases = {
        "linear": (synth.distort_linear, 1.0),      # affine -> expect near-perfect
        "nonlinear": (synth.distort_nonlinear, 2.0),  # tone+sat -> expect excellent
    }
    for cname, (distort, thresh) in cases.items():
        src = distort(ref)                 # simulated "video 2"
        save(f"{cname}_distorted.png", src)
        res = match(src, ref, corresponded=True, size=65)
        print(f"\n-- distortion: {cname} --")
        print(format_report(res))
        matched = apply_lut(src, res.lut)
        save(f"{cname}_matched.png", matched)

        b, a = res.de_before["mean"], res.de_after["mean"]
        check(f"{cname}: LUT accuracy mean dE00 < {thresh}", a < thresh, f"(got {a:.3f})")
        check(f"{cname}: improved >=5x", b / max(a, 1e-9) >= 5.0,
              f"(before {b:.2f} -> after {a:.3f}, {b/max(a,1e-9):.1f}x)")


def test_distribution():
    """Distribution mode: match WITHOUT using pixel correspondence.
    We still secretly have ground truth (same scene, known grade) so we can
    measure real dE00 even though the matcher only saw the two distributions."""
    print("\n=== 4. Distribution mode (no correspondence) ===")
    ref = synth.build_reference()
    src = synth.distort_nonlinear(ref)  # aligned GT exists, but matcher won't use it
    res = match(src, ref, corresponded=False, size=65)
    print(format_report(res))
    matched = apply_lut(src, res.lut)
    from colourmatik.metrics import image_delta_e00, summarize
    b = summarize(image_delta_e00(src, ref))["mean"]
    a = summarize(image_delta_e00(matched, ref))["mean"]
    print(f"  (ground-truth check) per-pixel dE00: before {b:.3f} -> after {a:.3f}")
    # Same scene, known grade: the judge must keep the accurate candidate here
    # (the naturalness penalties exist for UNRELATED content, not for this).
    check("distribution: real dE00 after < 1.5", a < 1.5,
          f"(after {a:.3f}, chose {res.method}; scores "
          + ", ".join(f"{k} {v:.2f}" for k, v in sorted(res.scores.items(), key=lambda kv: kv[1])) + ")")
    check("distribution: recolour improves real dE00 >=3x", b / max(a, 1e-9) >= 3.0,
          f"(before {b:.2f} -> after {a:.3f}, {b/max(a,1e-9):.1f}x)")


def test_skin():
    """Skin-tone protection: detection specificity + weighted fit lowers skin dE00."""
    print("\n=== 5. Skin-tone protection ===")
    from colourmatik.skin import skin_probability
    from colourmatik import transforms as tfm
    from colourmatik.colorspace import decode, encoded_to_lab
    from colourmatik.metrics import delta_e00

    ref, mask = synth.build_portrait()
    save("portrait_reference.png", ref)
    p = skin_probability(ref)
    face_p, bg_p = float(p[mask].mean()), float(p[~mask].mean())
    check("skin detected on face", face_p > 0.5, f"(face prob {face_p:.2f})")
    check("skin NOT on background", bg_p < 0.15, f"(bg prob {bg_p:.2f})")

    # Constrained model (poly1) so protection must trade off -> effect is visible.
    src = synth.distort_nonlinear(ref)
    S_lin, T_lin = decode(src).reshape(-1, 3), decode(ref).reshape(-1, 3)
    skin_p = skin_probability(src).reshape(-1)
    ref_lab = encoded_to_lab(ref).reshape(-1, 3)
    m = mask.reshape(-1)

    def skin_de(weights):
        f = tfm.fit_polynomial(S_lin, T_lin, degree=1, weights=weights)
        lut = build_lut(f, size=33)
        out_lab = encoded_to_lab(apply_lut(src, lut)).reshape(-1, 3)
        return float(delta_e00(out_lab[m], ref_lab[m]).mean())

    de_plain = skin_de(None)
    de_prot = skin_de(1.0 + 8.0 * skin_p)
    print(f"  skin dE00 (poly1):  unprotected {de_plain:.3f} -> protected {de_prot:.3f}")
    check("skin protection lowers skin dE00", de_prot < de_plain - 1e-3,
          f"({de_plain:.3f} -> {de_prot:.3f})")

    res = match(src, ref, corresponded=True, size=65, skin_protect=True)
    check("match reports skin accuracy", res.de_skin_after is not None,
          f"(skin dE00 {res.de_skin_after})")


def test_lut_correctness():
    print("\n=== 2. .cube correctness vs independent reader (colour-science) ===")
    ref = synth.build_reference()
    src = synth.distort_nonlinear(ref)

    # fit a real transform, bake to LUT, write .cube
    S = decode(src).reshape(-1, 3)
    T = decode(ref).reshape(-1, 3)
    f = tf_mod.fit_polynomial(S, T, degree=3)
    lut = build_lut(f, size=33)
    cube = OUT / "roundtrip.cube"
    write_cube(cube, lut, title="roundtrip")

    # intended transform, evaluated directly (ground truth for the LUT)
    out_direct = np.clip(encode(np.clip(f(decode(src.reshape(-1, 3))), 0, None)), 0, 1)

    # our own LUT application
    out_mine = apply_lut(src, lut).reshape(-1, 3)

    # independent, spec-correct reader applies the WRITTEN FILE
    lut3d = colour.io.read_LUT(str(cube))
    out_colour = np.clip(np.asarray(lut3d.apply(src)).reshape(-1, 3), 0, 1)

    d_mine = float(np.mean(np.abs(out_mine - out_direct)))
    d_colour = float(np.mean(np.abs(out_colour - out_direct)))
    d_cross = float(np.max(np.abs(out_mine - out_colour)))

    check("our apply matches intended transform", d_mine < 5e-3, f"(mean|d|={d_mine:.5f})")
    check("WRITTEN .cube (read by colour-science) matches intended transform",
          d_colour < 5e-3, f"(mean|d|={d_colour:.5f})  <- ordering/format proof")
    check("our apply == colour-science apply", d_cross < 5e-3, f"(max|d|={d_cross:.5f})")


def test_identity():
    print("\n=== 3. Identity LUT sanity ===")
    ref = synth.build_reference()
    ident = build_lut(lambda x: x, size=33)
    out = apply_lut(ref, ident)
    d = float(np.max(np.abs(out - ref)))
    check("identity transform LUT ~ passthrough", d < 5e-3, f"(max|d|={d:.5f})")


def test_decode_plan():
    """Frames must be decoded the way Premiere shows them: matrix by tag (else
    Rec.709 for HD / 601 for SD), range by tag, HDR tone-mapped to SDR."""
    print("\n=== 4. Frame decoding: colour matrix / range / HDR plan ===")
    from colourmatik import io as cmio
    cases = {
        "untagged HD -> bt709": (
            "Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 1920x1080, 25921 kb/s, 24 fps",
            "in_color_matrix=bt709:in_range=tv", None),
        "untagged SD -> bt601": (
            "Stream #0:0: Video: mpeg4, yuv420p, 720x576, 25 fps",
            "in_color_matrix=bt601:in_range=tv", None),
        "tagged 709 full-range": (
            "Stream #0:1[0x2](und): Video: h264 (Constrained Baseline) (avc1 / 0x31637661), yuv420p(pc, bt709/bt709/iec61966-2-1, progressive), 1280x720, 14219 kb/s",
            "in_color_matrix=bt709:in_range=pc", None),
        "tagged 709 prores 4444 12-bit": (
            "Stream #0:0[0x1]: Video: prores (4444) (ap4h / 0x68347061), yuv444p12le(tv, bt709, progressive), 4608x3164, 1976385 kb/s",
            "in_color_matrix=bt709:in_range=tv", None),
        "iPhone HLG -> bt2020 + tone-map": (
            "Stream #0:0[0x1](und): Video: hevc (Main 10) (hvc1 / 0x31637668), yuv420p10le(tv, bt2020nc/bt2020/arib-std-b67), 1920x1080, 12635 kb/s, 25 fps",
            "in_color_matrix=bt2020:in_range=tv", "arib-std-b67"),
    }
    for name, (banner, want, want_hdr) in cases.items():
        args, hdr = cmio._decode_plan(cmio._parse_ffmpeg_banner(banner))
        vf = args[args.index("-vf") + 1] if "-vf" in args else ""
        check(f"decode plan: {name}", want in vf and hdr == want_hdr, f"(got {vf!r}, hdr={hdr})")
    args, hdr = cmio._decode_plan(cmio._parse_ffmpeg_banner(
        "Stream #0:0: Video: png, rgb24(pc), 1920x1080, 25 fps"))
    check("decode plan: RGB source gets no matrix filter", args == [] and hdr is None, f"(got {args})")
    d = cmio._parse_ffmpeg_banner("Duration: 00:01:02.50, start: 0.000000, bitrate: 1 kb/s")
    check("banner duration parsed", abs(d.get("duration", 0) - 62.5) < 1e-6, f"(got {d})")

    # HLG reference white (signal 0.75 = 203 nits, BT.2408) must land on SDR white,
    # HLG black on black, and a pure BT.2020 red must stay red after the
    # primaries conversion (no channel swap, no hue flip).
    white = cmio._hdr_to_sdr(np.full((1, 1, 3), 0.75), "arib-std-b67")[0, 0]
    black = cmio._hdr_to_sdr(np.zeros((1, 1, 3)), "arib-std-b67")[0, 0]
    red = cmio._hdr_to_sdr(np.array([[[0.6, 0.0, 0.0]]]), "arib-std-b67")[0, 0]
    check("HLG 0.75 -> SDR white", float(white.min()) > 0.93 and float(white.max()) <= 1.0, f"(got {white.round(3)})")
    check("HLG 0 -> black", float(black.max()) < 1e-3, f"(got {black.round(4)})")
    check("HLG red stays red", red[0] > 0.5 and red[1] < 0.2 and red[2] < 0.2, f"(got {red.round(3)})")
    pq_white = cmio._hdr_to_sdr(np.full((1, 1, 3), 0.58), "smpte2084")[0, 0]
    check("PQ 0.58 (~203 nits) -> SDR white", float(pq_white.min()) > 0.93, f"(got {pq_white.round(3)})")

    # frames stream from ffmpeg as PPM: 8-bit, 16-bit (HDR) and a truncated stream
    rgb8 = (np.arange(2 * 3 * 3) % 256).astype(np.uint8).reshape(3, 2, 3)
    ppm8 = b"P6\n2 3\n255\n" + rgb8.tobytes()
    a = cmio._parse_ppm(ppm8)
    check("PPM 8-bit parsed", a is not None and a.shape == (3, 2, 3) and abs(a[2, 1, 2] * 255 - rgb8[2, 1, 2]) < 1e-9)
    rgb16 = (np.arange(2 * 3 * 3) * 3000 % 65536).astype(">u2").reshape(3, 2, 3)
    ppm16 = b"P6\n# comment-free\n2 3\n65535\n" + rgb16.tobytes()
    b = cmio._parse_ppm(ppm16)
    check("PPM 16-bit parsed", b is not None and b.shape == (3, 2, 3) and abs(b[1, 0, 1] * 65535 - rgb16[1, 0, 1]) < 1e-6,
          f"(got {None if b is None else b.shape})")
    check("PPM truncated -> None (falls back to PNG)", cmio._parse_ppm(ppm16[:-5]) is None)


def _scene(rng, h=240, w=360):
    """A soft-lit synthetic 'scene': gradient + shapes, moderate chroma."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    base = 0.25 + 0.5 * (x / w) * (0.6 + 0.4 * (y / h))
    img = np.stack([base * 0.95, base * 0.9, base * 1.0], -1)
    for _ in range(12):
        cy, cx, r = rng.uniform(0, h), rng.uniform(0, w), rng.uniform(15, 60)
        m = ((y - cy) ** 2 + (x - cx) ** 2) < r * r
        img[m] = np.clip(img[m] * rng.uniform(0.5, 1.5, 3) + rng.uniform(-0.15, 0.15, 3), 0, 1)
    img += rng.normal(0, 0.01, img.shape)
    return np.clip(img, 0.0, 1.0)


def test_robustness():
    """The field failures of 1.7.x, each reduced to a synthetic case that must
    stay fixed: contrast explosion on a flat source, hue twisting of a colour
    the reference lacks, green blotches from a small saturated reference prop,
    a degenerate single-colour source, log-to-log identity, and 'Same scene'
    clicked for two different shots."""
    print("\n=== 6. Robustness on the field failure cases ===")
    from colourmatik.match import _naturalness_probe, _naturalness
    from colourmatik.colorspace import encoded_to_oklab
    rng = np.random.default_rng(7)
    wide = _scene(rng)                                   # a normal, wide-range reference

    # 1) flat sky -> wide reference: no contrast explosion, no banding slopes
    y, x = np.mgrid[0:240, 0:360].astype(np.float64)
    sky = np.stack([0.55 + 0.04 * y / 240, 0.62 + 0.04 * y / 240, 0.72 + 0.03 * y / 240], -1)
    sky = np.clip(sky + rng.normal(0, 0.004, sky.shape), 0, 1)
    res = match(sky, wide, corresponded=False, size=33)
    m = _naturalness(_naturalness_probe(sky, "sRGB"), res.lut, "sRGB")
    check("flat sky: local contrast amplified < 2.5x", m["detail"] < 2.5,
          f"(x{m['detail']:.2f}, chose {res.method})")
    from colourmatik.lut import lut_steepness
    check("flat sky: shipped LUT slope <= 6", lut_steepness(res.lut) <= 6.0 + 1e-6,
          f"({lut_steepness(res.lut):.1f})")

    # 2) orange lamp vs a reference full of green screens: the lamp stays orange
    src = _scene(rng)
    lamp = ((y - 120) ** 2 + (x - 180) ** 2) < 40 ** 2
    src[lamp] = [0.95, 0.55, 0.15]
    ref = _scene(rng)
    scr = ((y - 100) ** 2 / 2 + (x - 200) ** 2) < 60 ** 2
    ref[scr] = [0.15, 0.85, 0.35]
    res = match(src, ref, corresponded=False, size=33)
    out = apply_lut(src, res.lut)
    ho = np.degrees(np.arctan2(*encoded_to_oklab(out[lamp].mean(0))[[2, 1]]))
    hs = np.degrees(np.arctan2(*encoded_to_oklab(src[lamp].mean(0))[[2, 1]]))
    dh = abs((ho - hs + 180) % 360 - 180)
    check("orange lamp does not turn green", dh < 40, f"(hue moved {dh:.0f} deg, chose {res.method})")

    # 3) a small saturated prop in the reference must not blotch the neutral source
    neutral = np.repeat(np.linspace(0.15, 0.75, 360)[None, :, None], 240, axis=0)
    neutral = np.clip(np.repeat(neutral, 3, axis=2) + rng.normal(0, 0.01, (240, 360, 3)), 0, 1)
    res = match(neutral, ref, corresponded=False, size=33)
    m = _naturalness(_naturalness_probe(neutral, "sRGB"), res.lut, "sRGB")
    check("neutral source stays blotch-free (neutral spread < 2.5)", m["nspread"] < 2.5,
          f"({m['nspread']:.2f}, chose {res.method})")

    # 4) single-colour (green screen) source: finite, bounded, no explosion
    flat = np.tile(np.array([0.1, 0.8, 0.2]), (240, 360, 1)) + rng.normal(0, 0.003, (240, 360, 3))
    res = match(np.clip(flat, 0, 1), wide, corresponded=False, size=33)
    check("green-screen source: LUT finite and in range",
          np.isfinite(res.lut).all() and res.lut.min() >= 0 and res.lut.max() <= 1)
    check("green-screen source: LUT slope bounded", lut_steepness(res.lut) <= 6.0 + 1e-6,
          f"({lut_steepness(res.lut):.1f})")

    # 5) log-to-log identity: matching a clip to itself in S-Log3 is a no-op
    logc = np.clip(wide * 0.6 + 0.1, 0, 1)
    res = match(logc, logc, corresponded=True, tf="SLog3", size=33)
    d = float(np.abs(apply_lut(logc, res.lut) - logc).max())
    check("S-Log3 self-match is identity", d < 0.02, f"(max|d|={d:.4f}, chose {res.method})")

    # 6) 'Same scene' clicked for two different shots -> distribution fallback
    res = match(_scene(rng), _scene(np.random.default_rng(99)), corresponded=True, size=33)
    check("mis-clicked 'Same scene' falls back to distribution matching",
          res.corresponded is False, f"(chose {res.method})")




def test_look_transfer():
    """Different-scene matching must not read what is IN the picture as a colour
    cast or as exposure. Each case is a field failure of 1.8.3 reduced to a
    synthetic pair: grass and sky against a night street (purple sky), a bright
    face against a frame full of dark clothes (dark green face), a hand against
    an all-blue aerial (blue hand), a moon above a dusk sky against a sunset (a
    white disc), a smoke element on black against a daylight plate (grey fog)."""
    print("\n=== 12. Look transfer: content is not a cast, nor exposure ===")
    from colourmatik.colorspace import encoded_to_oklab
    rng = np.random.default_rng(11)
    h, w = 240, 360
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)

    def noisy(img, s=0.012):
        return np.clip(img + rng.normal(0, s, img.shape), 0.0, 1.0)

    def hue_move(a, b, mask):
        oa, ob = encoded_to_oklab(a[mask].mean(0)), encoded_to_oklab(b[mask].mean(0))
        d = np.degrees(np.arctan2(ob[2], ob[1]) - np.arctan2(oa[2], oa[1]))
        return abs((d + 180) % 360 - 180), float(np.hypot(ob[1], ob[2]) / max(np.hypot(oa[1], oa[2]), 1e-9))

    # 1) grass + blue sky -> a dark street under orange lamps
    src = np.empty((h, w, 3))
    sky = y < 110
    src[sky] = np.stack([0.42 + 0.10 * y / h, 0.62 + 0.08 * y / h, 0.90 - 0.05 * y / h], -1)[sky]
    src[~sky] = np.array([0.30, 0.58, 0.16]) * (0.75 + 0.5 * rng.random((h, w, 1)))[~sky]
    src = noisy(src)
    night = np.repeat((0.04 + 0.16 * rng.random((h, w, 1))), 3, axis=2) * np.array([1.08, 1.0, 0.9])
    for cy, cx in ((60, 80), (70, 250), (150, 170)):
        glow = np.exp(-(((y - cy) ** 2 + (x - cx) ** 2) / (2 * 28.0 ** 2)))[..., None]
        night = night + glow * np.array([0.85, 0.5, 0.12])
    night = noisy(night)
    res = match(src, night, corresponded=False, size=33)
    out = apply_lut(src, res.lut)
    d_sky, _ = hue_move(src, out, sky)
    d_grass, _ = hue_move(src, out, ~sky)
    check("grass+sky vs night street: the sky stays blue", d_sky < 20, f"(hue moved {d_sky:.0f} deg, chose {res.method})")
    check("grass+sky vs night street: the grass stays green", d_grass < 20, f"(hue moved {d_grass:.0f} deg)")
    check("unlike shots ship the look transfer", res.method == "grade", f"(chose {res.method})")

    # 2) a cast on the reference's neutrals IS the look, and is carried over
    a, b = _scene(rng), _scene(rng)
    cool = np.clip(b * np.array([0.90, 1.0, 1.12]), 0, 1)
    res = match(a, cool, corresponded=False, size=33)
    grey = np.repeat(np.linspace(0.25, 0.8, 64)[:, None], 3, axis=1)
    ob = encoded_to_oklab(apply_lut(grey[None], res.lut)[0])[:, 2].mean()
    tb = (encoded_to_oklab(np.clip(grey * np.array([0.90, 1.0, 1.12]), 0, 1))[:, 2]).mean()
    check("a cool reference cools the neutrals", ob < 0.4 * tb, f"(greys moved {ob:+.4f} in Oklab b, reference cast {tb:+.4f}, chose {res.method})")

    # 3) a reference full of dark clothes does not drag a bright shot into the dark
    bright = noisy(np.clip(0.45 + 0.5 * _scene(rng), 0, 1))
    clothes = _scene(rng)
    dark = rng.random((h, w)) < 0.62
    clothes[dark] = (0.03 + 0.06 * rng.random((h, w, 1)))[dark] * np.array([0.9, 1.0, 0.95])
    res = match(bright, noisy(clothes), corresponded=False, size=33)
    out = apply_lut(bright, res.lut)
    ms, mo, mr = (float(np.median(encoded_to_oklab(v.reshape(-1, 3))[:, 0])) for v in (bright, out, clothes))
    check("dark clothes in the reference are not exposure: midtones go at most part of the way",
          mo >= mr + 0.35 * (ms - mr), f"(median lightness {ms:.2f} -> {mo:.2f}, reference {mr:.2f}, chose {res.method})")

    # 4) a hand against an all-blue aerial: skin keeps its hue and its colour
    hand = np.repeat(0.35 + 0.3 * (x / w)[..., None], 3, axis=2)
    skin = ((y - 130) ** 2 / 1.5 + (x - 200) ** 2) < 70 ** 2
    hand[skin] = np.array([0.80, 0.56, 0.44]) * (0.8 + 0.3 * rng.random((h, w, 1)))[skin]
    hand = noisy(hand)
    aerial = noisy(np.stack([0.05 + 0.10 * y / h, 0.25 + 0.15 * y / h, 0.55 + 0.20 * y / h], -1))
    res = match(hand, aerial, corresponded=False, size=33)
    out = apply_lut(hand, res.lut)
    d_skin, c_skin = hue_move(hand, out, skin)
    check("skin against an all-blue reference keeps its hue", d_skin < 18, f"(hue moved {d_skin:.0f} deg, chose {res.method})")
    check("skin against an all-blue reference keeps its colour", c_skin > 0.5, f"(chroma x{c_skin:.2f})")

    # 5) the brightest thing in the frame is not pushed past white
    dusk = np.stack([0.10 + 0.10 * y / h, 0.22 + 0.12 * y / h, 0.45 + 0.10 * y / h], -1)
    jet = (np.abs(y - 150) < 22) & (np.abs(x - 190) < 120)
    dusk[jet] = np.array([0.33, 0.35, 0.37]) * (0.6 + 0.6 * rng.random((h, w, 1)))[jet]
    moon = ((y - 50) ** 2 + (x - 250) ** 2) < 9 ** 2          # 0.3% of the frame
    dusk[moon] = [0.95, 0.62, 0.22]
    dusk = noisy(dusk, 0.006)
    sun = np.stack([0.85 - 0.35 * y / h, 0.55 - 0.3 * y / h, 0.18 - 0.1 * y / h], -1)
    sun = np.clip(sun + np.exp(-(((y - 90) ** 2 + (x - 240) ** 2) / (2 * 45.0 ** 2)))[..., None], 0, 1)
    sun[y > 170] *= 0.15                                       # a dark foreground
    res = match(dusk, noisy(sun), corresponded=False, size=33)
    out = apply_lut(dusk, res.lut)
    _, c_moon = hue_move(dusk, out, moon)
    check("an orange moon is not turned into a white disc", c_moon > 0.4 and out[moon].mean(0).min() < 0.9,
          f"(chroma x{c_moon:.2f}, rgb {np.round(out[moon].mean(0), 2)}, chose {res.method})")

    # 6) a smoke element on black against a daylight plate: black is not fog
    elem = np.zeros((h, w, 3))
    puff = np.exp(-(((y - 130) ** 2 + (x - 180) ** 2) / (2 * 38.0 ** 2)))
    elem += (puff * (puff > 0.25))[..., None] * np.array([0.42, 0.40, 0.36])
    elem = np.clip(elem + np.abs(rng.normal(0, 0.003, elem.shape)), 0, 1)
    plate = noisy(np.clip(0.3 + 0.75 * _scene(rng), 0, 1))
    plate[:8] = 0.02                                           # the plate does hold a true black
    res = match(elem, plate, corresponded=False, size=33)
    out = apply_lut(elem, res.lut)
    bg = float(np.median(out[puff < 0.05]))
    check("black behind a smoke element stays dark", bg < 0.12, f"(background {bg:.3f}, chose {res.method})")

    # 7) alike shots are still matched in full: same set, another grade
    ref = synth.build_reference()
    res = match(synth.distort_nonlinear(ref), ref, corresponded=False, size=33)
    check("alike shots still get full distribution matching", res.method != "grade", f"(chose {res.method})")


def test_mac_engine_autostart():
    """On 25 Nov 2026 a reinstall left the Mac engine running only as a child of
    the installer: `bootout` returns before launchd has removed the old job, the
    `bootstrap` that followed at once failed with "5: Input/output error" (and
    was hidden), and macOS stopped the stray engine with the installer's admin
    helper 3 h 43 min later. Reproduced on the Mac; these guard the fix."""
    print("\n=== 13. Mac engine autostart: launchd holds the engine after an install ===")
    root = Path(__file__).resolve().parent.parent
    sec = (root / "mac/app/install-mac.sh").read_text()
    sec = sec[sec.index("# 5) start the engine"):]
    i_out = sec.index("launchctl bootout")
    i_wait = sec.index('launchctl print "gui/$USER_UID/$LABEL" >/dev/null 2>&1 || break')
    i_boot = sec.index('launchctl bootstrap "gui/$USER_UID" "$PLIST"')
    check("installer waits until the old engine job is gone before registering the new one",
          i_out < i_wait < i_boot)
    check("installer retries and asks launchd whether it holds the job", "AGENT_OK=1" in sec
          and 'launchctl print "gui/$USER_UID/$LABEL" >/dev/null 2>&1; then AGENT_OK=1' in sec)
    code = "\n".join(l for l in sec.splitlines() if not l.lstrip().startswith("#"))
    check("no plain nohup fallback (it dies with the installer's admin helper)", "nohup" not in code)
    check("the last-resort engine runs in a session of its own", "start_new_session=True" in sec)
    up = (root / "update.command").read_text()
    check("the updater re-registers the engine when launchd does not hold it",
          'launchctl bootstrap "gui/$(id -u)" "$PLIST"' in up and 'pkill -f "colourmatik.webapp"' in up)


def test_windows_engine_keeper():
    """Before 1.8.5 the Windows launcher started the engine once and left: an
    engine that died stayed dead until the next login. windows/keeper.py keeps it
    running. Here the real keeper runs with a stand-in engine, in a hurry (its
    second is 1/20 s; not on Windows: its lock is stood in for). The rest of it
    is tests/windows_keeper_test.ps1, on a real Windows."""
    print("\n=== 14. Windows engine keeper: an engine that stops comes back ===")
    import os, shutil, signal, socket, subprocess, sys, tempfile, time
    root = Path(__file__).resolve().parent.parent
    win = root / "windows"
    tmp = Path(tempfile.mkdtemp(prefix="cmk keeper & test-"))
    (tmp / "app/colourmatik").mkdir(parents=True); (tmp / "app/colourmatik/__init__.py").write_text("")
    with socket.socket() as k:
        k.bind(("127.0.0.1", 0)); port = k.getsockname()[1]
    (tmp / "app/colourmatik/webapp.py").write_text(f"""
import http.server, os, sys, time, pathlib
here = pathlib.Path(r"{tmp}")
with open(here / "starts.txt", "a") as f: f.write(f"{{os.getpid()}} {{time.time()}}\\n")
(here / "env.txt").write_text("\\n".join(f"{{k}}={{v}}" for k, v in os.environ.items()))
print("engine says \u015f")
if (here / "broken").exists(): sys.exit(3)
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self): os._exit(0)
    def do_GET(self):
        while (here / "hung").exists(): time.sleep(.1)
        self.send_response(200); self.end_headers(); self.wfile.write(b'{{"name": "colourMatik", "version": "9"}}')
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", {port}), H).serve_forever()
""", encoding="utf-8")
    (tmp / "drive.py").write_text(f"""
import importlib.util, os, sys
s = importlib.util.spec_from_file_location("keeper", r"{win / 'keeper.py'}"); k = importlib.util.module_from_spec(s); s.loader.exec_module(k)
k.ROOT, k.PY, k.PORT, k.TICK, k.fix_links = r"{tmp / 'app'}", sys.executable, {port}, .05, lambda: None
if os.path.exists(r"{tmp / 'old'}"): k.STUCK = -1
if os.name != "nt": k.is_engine = lambda pid: str(pid) != (open(r"{tmp / 'foreign'}").read() if os.path.exists(r"{tmp / 'foreign'}") else "")
if os.name != "nt":
    import fcntl
    def take_lock():
        fd = os.open(k.LOCK, os.O_RDWR | os.O_CREAT)
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); return fd
        except OSError: os.close(fd)
    k.take_lock = take_lock
k.keep()
""", encoding="utf-8")
    env = {**os.environ, "APPDATA": str(tmp / "r"), "LOCALAPPDATA": str(tmp / "l"), "PYTHONSTARTUP": "x", "CMKLOG": "x", "COLOURMATIK_MOVED": "1"}
    stopf, logf = tmp / "r/colourMatik/keeper.stop", tmp / "l/colourMatik/engine.log"
    keepers = []
    def keeper():
        keepers.append(subprocess.Popen([sys.executable, str(tmp / "drive.py")], env=env)); return keepers[-1]
    starts = lambda: [int(l.split()[0]) for l in (tmp / "starts.txt").read_text().splitlines()] if (tmp / "starts.txt").exists() else []
    def until(f, sec=15):
        t0 = time.time()
        while time.time() - t0 < sec:
            if f(): return True
            time.sleep(.02)
        return False
    def answers():
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=.3)
        try: c.request("GET", "/version"); return c.getresponse().status == 200
        except Exception: return False
        finally: c.close()
    kill = lambda pid: os.kill(pid, signal.SIGTERM)
    gone = lambda k: until(lambda: k.poll() is not None)
    try:
        a = keeper()
        up = until(answers)
        e = (tmp / "env.txt").read_text() if up else ""
        check("the keeper starts the engine, marked as kept, without other programs' Python settings or the updater's variables",
              up and "COLOURMATIK_KEEPER=1" in e and "PYTHONNOUSERSITE=1" in e and not any(x in e for x in ("PYTHONSTARTUP", "CMKLOG", "COLOURMATIK_MOVED")))
        b = keeper()
        check("a second keeper leaves, the engine is not touched", gone(b) and b.returncode == 0 and a.poll() is None and len(starts()) == 1)
        kill(starts()[-1])
        check("a killed engine comes back", until(lambda: len(starts()) == 2) and until(answers) and a.poll() is None)
        import urllib.request
        try: urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/restart", method="POST"), timeout=2)
        except OSError: pass
        t0 = time.time()
        check("\"Restart engine\" (it leaves by itself) brings a new one at once", until(lambda: len(starts()) == 3) and time.time() - t0 < .25 + .3 and until(answers), f"({time.time() - t0:.2f} s)")
        b = keeper(); time.sleep(.5)
        stopf.write_text(""); kill(starts()[-1])
        check("keeper.stop: the keeper leaves, and so does one that was waiting to take over",
              gone(a) and gone(b) and len(starts()) == 3 and not answers())
        a = keeper()
        check("the next keeper clears keeper.stop and starts the engine", until(answers) and not stopf.exists() and len(starts()) == 4)
        stopf.write_text(""); b = keeper(); time.sleep(.5); kill(starts()[-1])
        check("the updater's hand-over: the old keeper leaves, the new one takes over",
              gone(a) and until(lambda: len(starts()) == 5) and until(answers) and b.poll() is None and not stopf.exists())
        (tmp / "hung").write_text("")
        lock = tmp / "r/colourMatik/keeper.lock"
        pid, note = starts()[-1], lock.read_text()      # (on Windows .venv's python.exe starts the real one: the note names the first)
        c = keeper(); left = until(lambda: c.poll() is not None, 30)
        check("a slow engine that started just now is left alone", left and starts()[-1] == pid and lock.read_text() == note and len(note.split()) == 2, f"({left}, {starts()}, {note})")
        (tmp / "old").write_text("")
        c = keeper(); until(lambda: c.poll() is not None, 30); (tmp / "hung").unlink(); (tmp / "old").unlink()
        check("\"Start engine\" ends an engine that has long stopped answering, and a new one comes", until(lambda: starts()[-1] != pid) and until(answers))
        (tmp / "broken").write_text(""); n = len(starts()); kill(starts()[-1]); until(lambda: len(starts()) >= n + 3)
        t = [float(l.split()[1]) for l in (tmp / "starts.txt").read_text().splitlines()][n:]
        gaps = [y - x for x, y in zip(t, t[1:])]
        check("an engine that stops at once is retried less and less often", len(gaps) >= 2 and all(y > x + .4 for x, y in zip(gaps, gaps[1:])), f"({[round(g, 2) for g in gaps]})")
        (tmp / "broken").unlink()
        c = keeper()
        check("\"Start engine\" while the keeper rests: the new one takes its place at once", until(answers, 30) and gone(b) and c.poll() is None and not stopf.exists())
        stopf.write_text("")
        check("keeper.stop alone ends the engine too, not only the keeper", gone(c) and until(lambda: not answers()))
        lock.write_text(f"{os.getpid()} 1000000000"); (tmp / "foreign").write_text(str(os.getpid()))
        a = keeper()
        check("an old note with the number of another program harms nobody", until(answers) and not lock.read_text().startswith(f"{os.getpid()} "))
        stopf.write_text(""); gone(a)
        check("what the engine says is in engine.log, any letter", "engine says \u015f" in logf.read_text(encoding="utf-8"))
        with open(logf, "ab") as f: f.write(b"x" * 5_100_000)
        a = keeper(); until(answers)
        check("engine.log starts over at 5 MB", logf.stat().st_size < 1000 and logf.with_name("engine.log.old").exists())
        stopf.write_text(""); kill(starts()[-1]); gone(a)
    finally:
        for k in keepers:
            if k.poll() is None: k.kill()
        for pid in starts():
            try: kill(pid)
            except OSError: pass
        shutil.rmtree(tmp, ignore_errors=True)

    stop = 'type nul > "%APPDATA%\\colourMatik\\keeper.stop"'
    up = (win / "update-windows.cmd").read_text(encoding="utf-8")
    check("the updater writes keeper.stop before it stops the engine and starts the new keeper",
          up.index(stop) < up.index("'colourmatik.webapp'") < up.index('-I "%CMK_HOME%keeper.py"'))
    un = (win / "uninstall-windows.cmd").read_text(encoding="utf-8")
    check("the uninstaller writes keeper.stop before it stops the engine",
          un.index("keeper.stop") < un.index("'colourmatik.webapp'"))
    for name in ("install-windows.ps1", "diag.ps1"):
        t = (win / name).read_text(encoding="utf-8")
        check(f"{name} writes keeper.stop before it stops the engine",
              t.index('"keeper.stop"') < t.index('Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue'))
    old = (win / "engine-hidden.vbs").read_text(encoding="utf-8")
    users = [p.name for p in list(win.iterdir()) + list((root / "panel").iterdir()) + [root / "colourmatik/webapp.py"]
             if p.is_file() and p.suffix in (".ps1", ".cmd", ".js", ".py") and any(x in p.read_text(encoding="utf-8").lower() for x in ("wscript ", '"wscript', "wscript.exe\"", "wscript.shell"))]
    check("nothing starts VBScript any more (Windows 11 turns it off in 2027); updaters of 2.0.1 and older still find their file",
          "keeper.py" in old and len(old) < 1200 and not users, f"({users})")


def test_review_and_restart():
    """"Save for review" keeps everything needed to see why a match went wrong,
    only on this computer; "Show folder" opens review folders and nothing else;
    "Restart engine" exits only when something will start the engine again."""
    print("\n=== 15. Save for review + engine restart ===")
    import json as _json, os, tempfile, threading
    from colourmatik import webapp as W
    from colourmatik.lut import build_lut
    tmp = Path(tempfile.mkdtemp(prefix="cmk-review-"))
    saved = (W._REPORTS, W._MATCH_LOG, dict(W._JOBS))
    W._REPORTS, W._MATCH_LOG = tmp / "reports", tmp / "matches.log"
    try:
        rng = np.random.default_rng(3)
        ref, src = rng.random((90, 160, 3)), rng.random((90, 160, 3))
        grade = build_lut(lambda x: x * np.array([1.05, 1.0, 0.92]), size=17)
        W._JOBS["r1"] = {"lut": grade, "tf": "sRGB", "src1": src.astype(np.float32), "ref1": ref.astype(np.float32),
                         "alts": {"grade": grade, "sep": build_lut(lambda x: x ** 1.1, size=17)},
                         "scores": {"grade": 1.0, "sep": 2.0}, "method": "grade", "draft": False,
                         "src": str(tmp / "missing-target.mp4"), "ref": str(tmp / "missing-ref.mp4"),
                         "mode": "different", "frames": 7, "src_at": 1.5, "ref_at": None,
                         "src_range": None, "ref_range": None, "notes": ["n1"],
                         "judge": {"grade": {"twist": np.float64(0.0), "tone": 0.0}}}
        r = W.report_bad(W.ReportReq(rid="r1", note="sky went purple"))
        files = set(r.get("files", [])) if isinstance(r, dict) else set()
        check("a saved review holds reference, target, result, the other look and the LUT",
              {"1-reference.jpg", "2-target.jpg", "3-result.jpg", "4-other-look-sep.jpg",
               "colourMatik.cube", "report.json"} <= files, f"({sorted(files)})")
        info = _json.loads((Path(r["folder"]) / "report.json").read_text()) if files else {}
        check("report.json carries the decision: winner, scores, judge numbers, notes, the note",
              info.get("winner") == "grade" and info.get("scores", {}).get("sep") == 2.0
              and "grade" in (info.get("judge") or {}) and info.get("notes") == ["n1"]
              and info.get("note") == "sky went purple" and info.get("target_at") == 1.5)
        check("reviews live under the support folder's reports/", Path(r["folder"]).parent == W._REPORTS)
        miss = W.report_bad(W.ReportReq(rid="gone"))
        check("an evicted match says so instead of failing", getattr(miss, "status_code", 0) == 404)

        opened = []
        import subprocess as _sp
        saved_popen = _sp.Popen
        _sp.Popen = lambda args, **kw: opened.append(args)
        try:
            ok = W.reveal(W.RevealReq(path=r["folder"]))
            out = W.reveal(W.RevealReq(path=str(tmp)))
            esc = W.reveal(W.RevealReq(path=r["folder"] + "/../../.."))
        finally:
            _sp.Popen = saved_popen
        check("Show folder opens a review folder", isinstance(ok, dict) and ok.get("ok") and len(opened) == 1)
        check("Show folder refuses anything outside reports/ (also via ..)",
              getattr(out, "status_code", 0) == 403 and getattr(esc, "status_code", 0) == 403 and len(opened) == 1)

        exits = []
        saved_timer, saved_sup, saved_home = threading.Timer, W._supervised, os.environ.get("HOME")
        class _T:
            def __init__(self, t, fn): exits.append(t)
            def start(self): pass
        threading.Timer = _T
        try:
            W._supervised = lambda: True
            a = W.restart()
            W._supervised = lambda: False
            os.environ["HOME"] = str(tmp)          # no LaunchAgent here
            b = W.restart() if os.name != "nt" else None
        finally:
            threading.Timer, W._supervised = saved_timer, saved_sup
            if saved_home is not None:
                os.environ["HOME"] = saved_home
        check("a supervised engine restarts by exiting", isinstance(a, dict) and a.get("ok") and exits == [0.5])
        if os.name != "nt":
            check("an unsupervised engine without its login item refuses to exit",
                  getattr(b, "status_code", 0) == 409 and exits == [0.5])
        sup_env = os.environ.get("XPC_SERVICE_NAME")
        os.environ["XPC_SERVICE_NAME"] = "com.colourmatik.engine"
        try:
            check("launchd's job is recognised as supervised (XPC_SERVICE_NAME)", os.name == "nt" or W._supervised())
        finally:
            if sup_env is None: os.environ.pop("XPC_SERVICE_NAME", None)
            else: os.environ["XPC_SERVICE_NAME"] = sup_env
        st = (Path(__file__).resolve().parent.parent / "mac" / "app" / "engine-starter.applescript").read_text()
        check("the Mac starter kickstarts a held job and re-registers a missing one",
              "launchctl kickstart" in st and "launchctl bootstrap" in st)
        for panel in ("colourmatik-uxp/main.js", "colourmatik-cep/client/main.js"):
            js = (Path(__file__).resolve().parent.parent / panel).read_text()
            check(f"{panel.split('/')[0]}: the panel offers Start / Restart engine and Save for review",
                  "engineControl" in js and "/restart" in js and "/report_bad" in js and "/reveal" in js
                  and "colourMatik Engine.app" in js)
        uxp = (Path(__file__).resolve().parent.parent / "colourmatik-uxp/main.js").read_text()
        check("Premiere's panel never tries to launch a script on Windows (Premiere would refuse the panel)",
              "keeper.py" not in uxp and "engine-hidden" not in uxp and "Start menu" in uxp)
        iw = (Path(__file__).resolve().parent.parent / "windows/install-windows.ps1").read_text()
        check("Setup adds the Start menu entry that panel points at", '--links $User.Startup $User.Programs' in iw)
    finally:
        W._REPORTS, W._MATCH_LOG = saved[0], saved[1]
        W._JOBS.clear(); W._JOBS.update(saved[2])
        import shutil as _sh; _sh.rmtree(tmp, ignore_errors=True)


def test_bundled_runtime():
    """The installers carry the engine's own Python with its packages
    (runtime/): installing downloads nothing and runs no pip. Guards the parts
    that keep an install or update from ever ending without an engine."""
    print("\n=== 16. Bundled engine runtime: offline install, safe updates ===")
    root = Path(__file__).resolve().parent.parent
    rd = lambda p: (root / p).read_text(encoding="utf-8")
    req = rd("requirements.txt")
    check("POT is gone from the engine's requirements (nothing ever imported it)", "POT" not in req)
    for b in ("mac/app/build-runtime.sh", "windows/setup/build-runtime.ps1"):
        t = rd(b)
        check(f"{b}: a pinned python-build-standalone with its SHA-256", "20261110" in t and
              any(len(w) == 64 and all(c in "0123456789abcdef" for c in w) for w in t.replace('"', " ").split()))
        check(f"{b}: leaves out colour-science's 75 MB coverage report and the test suites",
              "htmlcov" in t and "tests" in t)
    sh = rd("setup.sh")
    check("setup.sh uses the bundled runtime before it ever looks for a system Python",
          sh.index('RT="$DIR/runtime"') < sh.index("find_py() {"))
    check("setup.sh builds the new .venv beside the old one and swaps only when it starts",
          sh.index("-m venv --system-site-packages .venv.new") < sh.index("rm -rf .venv && mv .venv.new .venv"))
    ps = rd("windows/setup.ps1")
    check("setup.ps1 never rebuilds .venv under a running engine",
          "$running" in ps and ps.index("if (-not $running)") < ps.index("-m venv --system-site-packages .venv.new"))
    import re as _re
    bare = [l for l in ps.splitlines() if _re.search(r"& \$\w*[Pp]y\w* (-W ignore )?-c", l) and "Invoke-Py" not in l
            and not l.lstrip().startswith("try { & $py -W ignore -c $code")]
    check("setup.ps1 runs Python checks through Invoke-Py (PowerShell 5.1 makes stderr fatal)",
          "function Invoke-Py" in ps and not bare, f"({bare})")
    check("setup.ps1 swaps by renaming (a folder in use cannot be renamed, so nothing changes)",
          'Rename-Item ".venv" ".venv.old"' in ps and 'Rename-Item ".venv.new" ".venv"' in ps)
    inst = rd("mac/app/install-mac.sh")
    check("the Mac installer unpacks runtime.zip on Apple Silicon and skips the Python download",
          '[ "$(/usr/bin/uname -m)" = "arm64" ]' in inst and inst.index('if [ -n "$USE_RT" ]; then')
          < inst.index('if [ -z "$USE_RT" ] && ! have_py; then'))
    upd = rd("update.command")
    check("the Mac updater swaps the runtime in only when its RUNTIME_ID changed",
          '[ "$NEW_RT" != "$OLD_RT" ]' in upd and upd.index('mv "$DIR/runtime" "$DIR/runtime.old"')
          < upd.index('mv "$DIR/runtime.new/runtime" "$DIR/runtime"'))
    fl = rd("windows/fetch-latest.ps1")
    check("the Windows updater never copies over the runtime in use; a new one is staged",
          "$_.Name -ne 'runtime'" in fl and "runtime.new" in fl)
    wu = rd("windows/update-windows.cmd")
    check("switch-runtime.ps1 runs after the engine is stopped and before the new keeper",
          wu.index("'colourmatik.webapp'") < wu.index("switch-runtime.ps1") < wu.index('keeper.py"', wu.index("switch-runtime.ps1")))
    iw = rd("windows/install-windows.ps1")
    check("Setup downloads nothing, and stops the engine before replacing its Python",
          "winget" not in iw + ps + rd("windows/setup/colourMatik.nsi") and
          iw.index("if (Test-Path $rtSrc) { Stop-Engine }") < iw.index('Copy-Item $rtSrc "$rtDst.new"'))
    import re, subprocess, tempfile
    gone = re.search(r"rm -rf (vendor/CanonCGT.*?)\n  rmdir", sh, re.S).group(1).replace("\\\n", " ").split()
    back = [g for g in gone if (root / g).exists()]
    check("setup takes away what earlier versions shipped - the same list on both systems, nothing this version has",
          len(gone) == 13 and not back and all('"' + g.replace("/", "\\") + '"' in ps for g in gone), f"({len(gone)} names, still here: {back})")
    with tempfile.TemporaryDirectory() as td:
        d = Path(td); (d / "vendor/CanonCGT/pretrained").mkdir(parents=True); (d / "vendor/mine").mkdir(); (d / "colourmatik").mkdir()
        for f in ("vendor/mine/x", "install.command", "colourmatik/neural.py", "colourmatik/match.py", "slot_1.cube"): (d / f).write_text("x")
        cut = sh[sh.index("if [ ! -e .git ]; then"):sh.index("# A freshly installed engine")]
        subprocess.run(["bash", "-ec", cut], cwd=d, check=True)
        left = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())
        check("...and leaves everything else alone", left == ["colourmatik/match.py", "slot_1.cube", "vendor/mine/x"], f"({left})")
    if sys.platform != "win32":
        with tempfile.TemporaryDirectory() as td:
            new, old = Path(td) / "colourMatik", Path(td) / ".previous it's"; new.mkdir()
            theirs = ["My LUTs/client.cube", "look.3dl", "still.exr", "a b\nc.txt", "notes.txt"]; ours = ["runtime/bin/python3", ".venv/x", "vendor/CanonCGT/w.bin", "install.command"]
            for f in theirs + ours + ["README.md", "colourmatik/match.py"]: (old / f).parent.mkdir(parents=True, exist_ok=True); (old / f).write_text("old")
            (new / "README.md").write_text("new"); (new / "colourmatik").mkdir()
            cut = inst[inst.index('if [ -d "$PREV" ]; then\n  /usr/bin/find'):inst.index('/bin/rm -rf "$PREV"\nprog 86')]
            subprocess.run(["bash", "-ec", cut], env={"PREV": str(old), "DEST": str(new)}, check=True)
            got = sorted(str(p.relative_to(new)) for p in new.rglob("*") if p.is_file())
            check("installing over an old copy on the Mac: everything a person kept in that folder comes along, the old engine does not",
                  got == sorted(theirs + ["README.md"]) and (new / "README.md").read_text() == "new", f"({got})")
    port = rd("windows/keep-port.ps1")
    check("the engine's port is reserved while the engine is stopped, and only called reserved when it is",
          wu.index("'colourmatik.webapp'") < wu.index("switch-runtime.ps1") and "keep-port.ps1" in rd("windows/switch-runtime.ps1") and "keep-port.ps1" in iw
          and "excludedportrange" not in rd("windows/install-effect.ps1") and port.index("if (Test-Kept)") > port.index("add excludedportrange"))
    check("a keeper of 1.9 that rests for five minutes is ended by Setup", "engine-hidden" in iw[iw.index("function Stop-Engine"):iw.index("# wait for the keeper to leave")])
    check("the updater says that Python is missing while the panel can still hear it",
          wu.index("FAIL|The engine's Python is missing") < wu.index("=92|Restarting the engine") < wu.index("'colourmatik.webapp'"))
    ini = rd("colourmatik/__init__.py")
    check("Windows: OpenBLAS is held to one thread before NumPy loads (it crashed the engine), warm-up included",
          'environ["OPENBLAS_NUM_THREADS"] = "1"' in ini and "import numpy" not in ini
          and all(t.index("import colourmatik.webapp") < t.index("import numpy") for t in (sh, ps)))
    check("setup warms the engine up under the installer's bar (the first match took 37 s, then 4)",
          sh.count("warm_up") >= 3 and ps.count("Warm-Up $") >= 3)
    check("the Mac installer keeps the match history before it replaces the program folder",
          inst.index('cp -p "$DEST/matches.log" "$SUPPORT/matches.log"') < inst.index('/bin/mv "$DEST" "$PREV"'))
    check("the Mac installer finishes the new copy before it moves the old one, and can put it back",
          inst.index('"$NEW/runtime/bin/python3" -c') < inst.index('/bin/mv "$DEST" "$PREV"')
          < inst.index('./setup.sh\' sh "$DEST"') < inst.rindex('/bin/rm -rf "$PREV"') and "&& put_back" in inst)
    sw = rd("windows/switch-runtime.ps1")
    check("switch-runtime.ps1 moves the old runtime aside, never deletes it in place",
          sw.index('Rename-Item "runtime" "runtime.old"') < sw.index('Rename-Item $new "runtime"')
          and 'Remove-Item "runtime" ' not in sw)
    for u in ("uninstall.command", "windows/uninstall-windows.cmd"):
        t = rd(u)
        check(f"{u} keeps the looks saved projects point at", "slot_*.cube" in t and "library" in t
              and 'rm -rf "$HOME/Library/Application Support/colourMatik"' not in t
              and 'rmdir /s /q "%APPDATA%\\colourMatik"' not in t)
    # Apple's "python3" on a Mac without the developer tools only opens a dialog:
    # 2.0.0 nearly shipped an installer that said "done" and left Premiere empty.
    if sys.platform == "darwin":
        import os, shutil, subprocess, tempfile, json as _json
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / "bin").mkdir(); (td / "home").mkdir()
            fake = td / "bin/python3"; fake.write_text("#!/bin/sh\nexit 1\n"); fake.chmod(0o755)
            prog = td / "colourMatik"; (prog / ".venv/bin").mkdir(parents=True)
            shutil.copy(root / "install-panel.sh", prog); shutil.copytree(root / "colourmatik-uxp", prog / "colourmatik-uxp")
            (prog / ".venv/bin/python").symlink_to(sys.executable)
            r = subprocess.run(["/bin/bash", str(prog / "install-panel.sh")], capture_output=True, text=True,
                               env={"HOME": str(td / "home"), "PATH": f"{td / 'bin'}:/usr/bin:/bin"})
            reg = td / "home/Library/Application Support/Adobe/UXP/PluginsInfo/v1/premierepro.json"
            ids = [p["pluginId"] for p in _json.loads(reg.read_text())["plugins"]] if reg.exists() else []
            check("the panel installs on a Mac without Apple's developer tools",
                  r.returncode == 0 and ids == ["com.colourmatik.panel"], f"(exit {r.returncode}, {ids}, {r.stderr[-80:]})")
    ba = rd("mac/app/build-app.sh")
    check("the Mac installer build bundles runtime.zip next to payload.zip",
          'build-runtime.sh" "$BUILD" "$MODE"' in ba and "Resources/runtime.zip" in ba)


def test_face_anchor():
    """Where both shots show people, the face's lightness is the exposure to
    match (faces.py finds them; transforms._levels_curve takes the anchor).
    On 12 real pairs with faces the look transfer's face-lightness error fell
    from 0.06-0.13 to 0.02-0.11; on 22 calibration pairs no alike / unlike
    decision changed. These guard the mechanics."""
    print("\n=== 17. Faces: exposure anchor and skin from real faces ===")
    from colourmatik import faces as fc
    from colourmatik.transforms import _levels_curve, fit_look
    from colourmatik.colorspace import linear_to_oklab
    check("the face model ships with the engine (YuNet, MIT)", fc._MODEL.exists()
          and (fc._MODEL.parent / "LICENSE-face_detection_yunet").exists())
    blank = np.full((360, 640, 3), 0.5)
    check("no face in a flat frame", fc.find_faces(blank) == [] and fc.face_mask(blank) is None)
    rng = np.random.default_rng(5)
    Ls, Lt = rng.uniform(0.15, 0.9, 20000), rng.uniform(0.1, 0.8, 20000)
    plain = _levels_curve(Ls, Lt)
    bent = _levels_curve(Ls, Lt, anchor=(0.70, 0.45))
    y0, y1 = float(plain(0.70)), float(bent(0.70))
    want = y0 + max(-0.15, min(0.15, 0.6 * (0.45 - y0)))
    check("the curve carries the face 60% of the way (at most 0.15)", abs(y1 - want) < 0.01,
          f"(face 0.70 -> {y0:.3f} without, {y1:.3f} with, wanted {want:.3f})")
    xs = np.linspace(0, 1, 501); d = np.diff(bent(xs))
    check("the bent curve stays monotone", bool((d > 0).all()))
    check("a face outside what the frame shows is ignored",
          abs(float(_levels_curve(Ls, Lt, anchor=(0.99, 0.2))(0.5)) - float(plain(0.5))) < 1e-9)
    # a bright face against darker faces in the reference
    src = np.clip(rng.uniform(0.05, 0.9, (30000, 3)), 0, 1)
    face_s = np.zeros(30000, bool); face_s[:3000] = True
    src[face_s] = np.array([0.85, 0.62, 0.50]) * rng.uniform(0.95, 1.05, (3000, 1))
    tgt = np.clip(rng.uniform(0.05, 0.9, (30000, 3)), 0, 1)
    face_t = np.zeros(30000, bool); face_t[:3000] = True
    tgt[face_t] = np.array([0.45, 0.30, 0.24]) * rng.uniform(0.95, 1.05, (3000, 1))
    L = lambda f, x: float(np.median(linear_to_oklab(f(x))[:, 0]))
    off = fit_look(src, tgt)
    on = fit_look(src, tgt, face_src=face_s, face_tgt=face_t)
    lt = float(np.median(linear_to_oklab(tgt[face_t])[:, 0]))
    e_off, e_on = abs(L(off, src[face_s]) - lt), abs(L(on, src[face_s]) - lt)
    check("faces in both shots bring the source face toward the reference face",
          e_on < 0.7 * e_off and on.info["face_anchor"] is not None, f"(error {e_off:.3f} -> {e_on:.3f})")
    check("faces in one shot only change nothing about exposure",
          fit_look(src, tgt, face_src=face_s).info["face_anchor"] is None)


def test_slot_retention():
    """A saved project points at slot numbers and the effect renders identity when
    the file is gone - so garbage collection may only remove what no project can
    still reference."""
    print("\n=== 7. Effect slot retention ===")
    import json, os, tempfile, time
    from colourmatik import webapp as W
    d = Path(tempfile.mkdtemp())
    old_dir, old_idx, old_budget = W._SLOT_DIR, W._SLOT_INDEX, W._SLOT_BUDGET
    W._SLOT_DIR, W._SLOT_INDEX = d, d / "slots.jsonl"
    try:
        now = time.time()
        day = 86400.0
        def mk(n, age_days, rid=None, draft=False, src="", t_off=0.0, size=1000):
            f = d / f"slot_{n}.cube"
            f.write_bytes(b"x" * size)
            t = now - age_days * day + t_off
            os.utime(f, (t, t))
            if rid is not None:
                with open(W._SLOT_INDEX, "a") as fh:
                    fh.write(json.dumps({"slot": n, "rid": rid, "draft": draft, "src": src, "t": t}) + "\n")
        # match A on clip X: result 1, slider steps 2..5 (all 30 days old)
        for i, n in enumerate([1, 2, 3, 4, 5]):
            mk(n, 30, rid="A", src="/clip/X.mp4", t_off=i)
        mk(6, 30, rid="DX", draft=True, src="/clip/X.mp4", t_off=-10)   # draft replaced by A
        mk(7, 30, rid="DY", draft=True, src="/clip/Y.mp4")              # draft, refine crashed
        mk(8, 30)                                                       # pre-index legacy slot
        mk(9, 2, rid="B", src="/clip/Z.mp4")                            # recent match B...
        mk(10, 2, rid="B", src="/clip/Z.mp4", t_off=1)
        mk(11, 2, rid="B", src="/clip/Z.mp4", t_off=2)
        mk(12, 2, rid="B", src="/clip/Z.mp4", t_off=3)                  # ...10 is superseded but young
        st = W._gc_slots(now=now)
        left = sorted(int(p.stem.split("_")[1]) for p in d.glob("slot_*.cube"))
        check("keeps each match's result and its last two states", {1, 4, 5} <= set(left), f"(left {left})")
        check("nothing goes while there is room: a copy of the clip may use a slider step", len(left) == 12, f"(left {left})")
        W._SLOT_BUDGET = 9500
        st = W._gc_slots(now=now); left = sorted(int(p.stem.split("_")[1]) for p in d.glob("slot_*.cube"))
        check("over budget: a replaced draft and old slider steps go first, oldest first, no more than needed", left == [1, 4, 5, 7, 8, 9, 10, 11, 12] and st["deleted"] == 3, f"(left {left})")
        check("keeps a draft whose refine never finished", 7 in left, f"(left {left})")
        check("keeps pre-index (legacy) slots", 8 in left, f"(left {left})")
        check("keeps young superseded slots (undo window)", {9, 10, 11, 12} <= set(left), f"(left {left})")
        # disk budget: only slots older than the keep window may go
        W._SLOT_BUDGET = 2500
        mk(20, 400, size=3000)
        W._gc_slots(now=now)
        left = sorted(int(p.stem.split("_")[1]) for p in d.glob("slot_*.cube"))
        check("over budget: a >180-day-old slot is removed", 20 not in left, f"(left {left})")
        check("over budget: younger live slots are never removed", {1, 4, 5, 7, 8} <= set(left), f"(left {left})")
        empty = Path(tempfile.mkdtemp())
        W._SLOT_DIR, W._SLOT_INDEX = empty, empty / "slots.jsonl"
        check("empty slot folder is fine", W._gc_slots(now=now)["files"] == 0)
    finally:
        W._SLOT_DIR, W._SLOT_INDEX, W._SLOT_BUDGET = old_dir, old_idx, old_budget


def test_slot_numbers():
    """Slot numbers of two computers do not meet, and the effect reads a slot in
    every language the host may be switched to."""
    print("\n=== 7b. Slot numbers and slot files ===")
    import os, shutil, subprocess, sys, tempfile
    from colourmatik import webapp as W
    from colourmatik.lut import write_cube
    saved = W._SLOT_DIR, W._SLOT_COUNTER, W._SLOT_INDEX
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        try:
            first = []
            for name in ("one", "two", "old"):
                W._SLOT_DIR = d / name; W._SLOT_COUNTER = W._SLOT_DIR / ".next_slot"; W._SLOT_INDEX = W._SLOT_DIR / "slots.jsonl"
                W._SLOT_DIR.mkdir()
                if name == "old":
                    W._SLOT_COUNTER.write_text("412"); (W._SLOT_DIR / "slot_430.cube").write_text("x")
                n = [W._next_slot() for _ in range(3)]
                check(f"{name}: numbers go on one by one", n == list(range(n[0], n[0] + 3)) and 0 < n[0] <= 99999, f"({n})")
                first.append(n[0])
            check("two computers count in different places, an old one goes on above its own", len({f // 10 for f in first}) == 3 and first[2] > 430, f"({first})")
        finally:
            W._SLOT_DIR, W._SLOT_COUNTER, W._SLOT_INDEX = saved
        lut = np.random.default_rng(0).random((65, 65, 65, 3)) * 1.1 - .05
        home = d / "Library/Application Support/colourMatik"; home.mkdir(parents=True)
        write_cube(home / "slot_1.cube", lut, whole=True)
        check("a slot file is the same look", np.abs(np.loadtxt(home / "slot_1.cube", skiprows=5).reshape(65, 65, 65, 3).transpose(2, 1, 0, 3) - lut).max() < 1e-6)
        if sys.platform == "darwin" and shutil.which("clang++"):
            cpp = (Path(__file__).resolve().parents[1] / "colourmatik-fx/colourMatik.cpp").read_text()
            part = cpp[cpp.index("static void cm_lut_path"):cpp.index("// ---- Per-thread LUT cache")]
            (d / "t.cpp").write_text("#include <cstdio>\n#include <cstdlib>\n#include <cstring>\n#include <cmath>\n#include <clocale>\ntypedef int A_long;\n#define CM_LUT_MAX 65\n#define CM_LUT_N3MAX (65*65*65)\n"
                                     + part + "\nstatic float a[CM_LUT_N3MAX*3];\nint main(int c, char **v) { int n = 0; for (int i = 1; i < c; i++) { setlocale(LC_ALL, v[i]); int ok = cm_load_lut_buf(1, a, &n);"
                                     " printf(\"%d %d \", ok, n); setlocale(LC_ALL, \"C\"); printf(\"%.6f\\n\", a[4]); } }")
            subprocess.run(["clang++", "-w", "-o", str(d / "t"), str(d / "t.cpp")], check=True, capture_output=True)
            got = subprocess.run([str(d / "t"), "C", "tr_TR.UTF-8", "de_DE.UTF-8"], env={"HOME": str(d)}, capture_output=True, text=True).stdout.split("\n")[:3]
            check("the effect reads it also where 0.5 is written 0,5", got == [f"1 65 {round(lut[1, 0, 0, 1], 6):.6f}"] * 3, f"({got})")


def test_right_frame():
    """The frame on screen at the playhead, not its neighbour (until 2.0.1 almost
    every second position gave the next one, camcorder files seconds later ones)."""
    print("\n=== 21b. The frame under the playhead ===")
    import subprocess, tempfile
    from concurrent.futures import ThreadPoolExecutor
    from colourmatik import io as cmio
    ff = cmio._ffmpeg_exe()
    h264 = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-bf", "2"]
    kinds = [("film.mp4", "24000/1001", h264), ("ntsc.mov", "30000/1001", ["-c:v", "prores_ks"]), ("p60.mkv", "60", h264 + ["-g", "120"]), ("pal.mp4", "25", h264),
             ("avchd.mts", "30000/1001", h264 + ["-g", "15", "-f", "mpegts"]), ("phone.ts", "30", h264 + ["-g", "250", "-f", "mpegts"]),
             ("dvd.mpg", "25", ["-c:v", "mpeg2video", "-g", "12", "-b:v", "8M"]), ("mj.avi", "25", ["-c:v", "mjpeg", "-q:v", "2"]), ("x.mxf", "25", ["-c:v", "mpeg2video", "-g", "12", "-bf", "2", "-b:v", "20M"])]
    with tempfile.TemporaryDirectory() as td:
        def one(k):
            name, rate, enc = k; f = Path(td) / name; fps = cmio._ratio(rate)
            subprocess.run([ff, "-v", "error", "-y", "-nostdin", "-f", "lavfi", "-i", f"color=black:s=320x180:r={rate}", "-frames:v", "300", "-vf",
                            "geq=lum='if(gt(mod(floor(N/pow(2,floor(X/32))),2),0),235,16)':cb=128:cr=128,format=yuv420p", *enc, str(f)], check=True)
            off = []
            for n in (0, 1, 2, 37, 101, 163, 250, 299):
                for late in (0.0, -4e-7, 0.9 / fps):            # its first instant, the same rounded down, just before the next
                    row = cmio.extract_frame(f, max(0.0, n / fps + late))[90]
                    off.append(sum(int(row[i * 32 + 16].mean() > .5) << i for i in range(10)) - n)
            return name, off
        with ThreadPoolExecutor(4) as ex:
            for name, off in ex.map(one, kinds):
                check(f"{name}: the right frame at every moment", not any(off), f"({off})")
        f = Path(td) / "grey.mp4"
        subprocess.run([ff, "-v", "error", "-y", "-nostdin", "-f", "lavfi", "-i", "color=0x406080:s=1280x720:r=25:d=0.2", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264",
                        "-qp", "0", "-colorspace", "bt709", str(f)], check=True)
        got = cmio.extract_frame(f, 0.0).reshape(-1, 3).mean(0) * 255
        check("a video's colours are read as bright as they are", np.abs(got - [64, 96, 128]).max() < 1.2, f"({got.round(2)})")


def test_clear_errors():
    """What a person reads when a clip cannot be used; the saved looks survive a
    bad moment; other websites and names stay out."""
    print("\n=== 21c. Clear errors, safe lists ===")
    import json, os, shutil, socket, subprocess, tempfile, threading, time
    from PIL import Image
    from fastapi.testclient import TestClient
    from colourmatik import io as cmio, webapp as W
    ff = cmio._ffmpeg_exe(); c = TestClient(W.app, base_url="http://127.0.0.1:8765")
    saved = W._LIB_DIR, W._LIB_JSON, W._UPDATE_CACHE, W._fetch_latest, W._SLOT_DIR, W.WORK
    with tempfile.TemporaryDirectory() as td:
        d = Path(td); why = lambda p: c.post("/frame", json={"path": str(p)}).json().get("error", "")
        rgb = np.dstack([np.tile(np.linspace(0, 255, 320), (180, 1)), np.full((180, 320), 90), np.tile(np.linspace(255, 0, 320), (180, 1))]).astype("uint8")
        Image.fromarray(rgb).save(d / "ok.png"); Image.fromarray(rgb).convert("CMYK").save(d / "print.jpg", quality=95); (d / "empty.mov").write_bytes(b"")
        subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=1", str(d / "song.m4a")], check=True)
        (d / "junk.mov").write_bytes(b"not a film" * 100)
        said = {"missing": why(d / "gone.mov"), "empty": why(d / "empty.mov"), "sound": why(d / "song.m4a"), "folder": why(d), "junk": why(d / "junk.mov"), "long": why(d / ("x" * 300 + ".mov"))}
        check("each reason has its own sentence, with the clip's name", "'gone.mov' was not found" in said["missing"] and "'empty.mov' is empty" in said["empty"] and "only sound" in said["sound"]
              and "damaged" in said["junk"] and all(said.values()) and not any("Error" in v and "Errno" in v for v in said.values()), str(said))
        if os.name != "nt" and os.geteuid():
            shutil.copy(d / "ok.png", d / "locked.png"); os.chmod(d / "locked.png", 0)
            check("a clip macOS does not let us read says where to allow it", "Privacy & Security" in why(d / "locked.png"), why(d / "locked.png"))
        m = c.post("/match_paths", json={"source_path": str(d / "ok.png"), "reference_path": str(d / "gone.mov")}).json()
        check("a match says which of the two clips is missing", "'gone.mov'" in m["error"], m["error"])
        check("a picture made for print (CMYK) is read in its own colours", np.abs(cmio.load_any(d / "print.jpg") - rgb / 255).mean() < .06, f"({np.abs(cmio.load_any(d / 'print.jpg') - rgb / 255).mean():.3f})")
        bars = np.full((360, 640, 3), .08); bars[45:-45] = np.random.default_rng(1).random((270, 640, 3))
        check("bars that a grade made grey are taken off too, a plain dark picture is not", cmio._strip_black_bars(bars).shape[0] <= 270 and cmio._strip_black_bars(np.random.default_rng(1).random((360, 640, 3)) * .1).shape[0] == 360)
        W._LIB_DIR = d / "lib"; W._LIB_JSON = d / "lib/library.json"
        try:
            for i in range(5):
                c.post("/library_add", json={"path": str(d / "ok.png")})
            ids = [i["id"] for i in W._lib_load()]
            ts = [threading.Thread(target=lambda i=i: codes.append(c.post("/library_del", json={"id": i}).status_code)) for i in ids[:4]]; codes = []
            [t.start() for t in ts]; [t.join() for t in ts]
            check("looks removed at the same moment: all gone, no error", codes == [200] * 4 and [i["id"] for i in W._lib_load()] == ids[4:], f"({codes})")
            real = Path.read_bytes
            Path.read_bytes = lambda s: (_ for _ in ()).throw(PermissionError(13, "busy")) if s.name == "library.json" else real(s)
            try:
                a = c.post("/library_add", json={"path": str(d / "ok.png")}).json(); l = c.get("/library_list").json()
            finally:
                Path.read_bytes = real
            check("a list that cannot be read for a moment is not written over", not a["ok"] and not l["ok"] and len(W._lib_load()) == 1)
            W._lib_save([{"id": "0" * 12, "path": "x", "name": "x"}] * 60)
            a = c.post("/library_add", json={"path": str(d / "ok.png")}).json()
            check("a full list says so instead of dropping the oldest", not a["ok"] and "60 looks" in a["error"] and len(W._lib_load()) == 60, str(a))
            W._LIB_JSON.write_text("{broken"); check("a damaged list is kept aside", W._lib_load() == [] and (d / "lib/library.damaged.json").exists())
            # the update check
            W._SLOT_DIR = d; W._UPDATE_CACHE = d / "u.json"; calls = []
            def fetch(etag=""):
                calls.append(1); raise OSError("offline")
            W._fetch_latest = fetch
            good = {"source": "r2:" + W._platform_key(), "checked_at": time.time() - 90000, "latest": {"version": "1.0.0", "url": "u"}, "etag": "", "error": None}
            W._UPDATE_CACHE.write_text(json.dumps(good)); quiet = c.get("/update_check").json(); hand = c.get("/update_check?force=1").json()
            check("no connection: \"Check for updates\" says so, the quiet check keeps what it knew", quiet["ok"] and quiet["version"] == "1.0.0" and not hand["ok"], str([quiet, hand]))
            old = json.loads(W._UPDATE_CACHE.read_text()); old["checked_at"] = time.time() - 70; W._UPDATE_CACHE.write_text(json.dumps(old)); n = len(calls); c.get("/update_check?force=1")
            old["checked_at"] = "yesterday"; W._UPDATE_CACHE.write_text(json.dumps(old)); r = c.get("/update_check")
            check("a failed check is tried again a minute later, and a broken note is no obstacle", len(calls) == n + 2 and r.status_code == 200, f"({n} -> {len(calls)})")
            W.WORK = d / "work"; W.WORK.mkdir()
            with open(d / "ok.png", "rb") as a1, open(d / "print.jpg", "rb") as a2:
                j = c.post("/match", files={"source": ("a.png", a1), "reference": ("b.jpg", a2)}).json()
            check("the web page's copies of the clips are gone after the match, the look is there", j.get("ok") and not list(W.WORK.rglob("in_*")) and list(W.WORK.rglob("*.cube")), str(j.get("error")))
        finally:
            W._LIB_DIR, W._LIB_JSON, W._UPDATE_CACHE, W._fetch_latest, W._SLOT_DIR, W.WORK = saved
    check("a website that gives this computer its own name gets nothing", c.get("/library_list", headers={"Host": "evil.example:8765"}).status_code == 403 and
          c.get("/version", headers={"Host": "127.0.0.1:8765"}).status_code == 200 and c.get("/version", headers={"Host": "localhost:8765"}).json()["home"])
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(); port = s.getsockname()[1]; done = []
    t = threading.Thread(target=lambda: (W._wait_for_port("127.0.0.1", port), done.append(1)), daemon=True); t.start(); time.sleep(.5); waited = not done; s.close(); t.join(5)
    check("a taken port is waited for, not died on", waited and bool(done))


def test_frame_cap_and_solver():
    """4K/6K frames are area-downscaled to 1920 px for matching (memory), HD is
    untouched bit for bit; the lattice solver works on any SciPy version."""
    print("\n=== 8. Frame size cap + solver fallback ===")
    import subprocess, tempfile
    from colourmatik import io as cmio
    d = Path(tempfile.mkdtemp())
    ff = cmio._ffmpeg_exe()
    for name, size in (("uhd.mp4", "3840x2160"), ("hd.mp4", "1920x1080"), ("vert.mp4", "2160x3840")):
        subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"testsrc2=size={size}:rate=25:duration=1", "-pix_fmt", "yuv420p",
                        str(d / name)], check=True)
    a = cmio.extract_frame(d / "uhd.mp4", 0.5)
    check("UHD frame capped to 1920x1080", a.shape == (1080, 1920, 3), f"(got {a.shape})")
    v = cmio.extract_frame(d / "vert.mp4", 0.5)
    check("vertical UHD capped to 1080x1920", v.shape == (1920, 1080, 3), f"(got {v.shape})")
    h1 = cmio.extract_frame(d / "hd.mp4", 0.5)
    h2 = cmio.extract_frame(d / "hd.mp4", 0.5, max_side=None)
    check("HD frame untouched (bit-identical)", h1.shape == (1080, 1920, 3) and float(np.abs(h1 - h2).max()) == 0.0)
    full = cmio.extract_frame(d / "uhd.mp4", 0.5, max_side=None)
    diff = abs(float(full.mean()) - float(a.mean()))
    check("area downscale keeps the picture's average", diff < 2e-3, f"(|mean diff| {diff:.5f})")
    # cinema bars: the frame under the playhead (the panels' normal path) kept
    # them until 2.0, so a third of every 2.39:1 film counted as "black"
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=1920x804:rate=25:duration=1",
                    "-vf", "pad=1920:1080:0:138:black", "-pix_fmt", "yuv420p", str(d / "bars.mp4")], check=True)
    b = cmio.load_any(d / "bars.mp4", t=0.5, frames=1)
    check("cinema bars are left out of the frame under the playhead", 780 <= b.shape[0] <= 804 and b.shape[1] == 1920
          and b[0].mean() > 0.05 and b[-1].mean() > 0.05, f"(got {b.shape})")
    pooled = cmio.load_any(d / "uhd.mp4", frames=7)
    check("pooled UHD stack is 7 capped frames", pooled.shape[1] == cmio.POOL_SIDE and pooled.shape[0] == 7 * 540 and pooled.dtype == np.float32,
          f"(got {pooled.shape})")
    # SciPy < 1.12 has no cg(rtol=...): the lattice fit must still work
    import scipy.sparse.linalg as spla
    real_cg = spla.cg
    def old_cg(A, b, x0=None, *, tol=1e-5, maxiter=None, M=None, **kw):
        if "rtol" in kw:
            raise TypeError("cg() got an unexpected keyword argument 'rtol'")
        return real_cg(A, b, x0=x0, rtol=tol, maxiter=maxiter, M=M)
    rng = np.random.default_rng(1)
    src = rng.random((20000, 3)); tgt = np.clip(src * 0.9 + 0.05, 0, 1)
    want = tf_mod.fit_lut_lattice(src, tgt, L=17)
    spla.cg = old_cg
    try:
        got = tf_mod.fit_lut_lattice(src, tgt, L=17)
    finally:
        spla.cg = real_cg
    check("lattice fit works with the pre-1.12 SciPy API", float(np.abs(got - want).max()) < 1e-6)


def test_update_check():
    """The engine reads releases.catheadai.com/colourmatik/latest.json (our R2
    server, not GitHub) at most once a day (a click: at most every 10 minutes),
    failures included; it takes this platform's entry - only a file on that
    server - and names itself honestly in the User-Agent."""
    print("\n=== 9. Update check: R2 latest.json, once a day, honest client ===")
    import json, tempfile, time, urllib.request, urllib.error
    from colourmatik import webapp as W
    d = Path(tempfile.mkdtemp())
    saved = (W._UPDATE_CACHE, W._fetch_latest, W._platform_key, W._SLOT_DIR)
    R2 = "https://releases.catheadai.com/colourmatik/"
    doc = {"version": "1.9.0",
           "mac": {"url": R2 + "colourMatik-mac.zip", "size": 5, "sha256": "AB", "version": "1.8.9"},
           "windows": {"url": R2 + "colourMatik-windows-setup.exe", "size": 7, "sha256": "CD", "version": "1.9.0"},
           "effect_windows": {"url": R2 + "colourMatik-effect-windows.zip", "size": 1, "sha256": "EF", "version": "1.8.1"}}
    calls = []
    mode = {"reply": "ok"}

    def fake_fetch(etag=""):
        calls.append(etag)
        if mode["reply"] == "fail":
            raise OSError("offline")
        if mode["reply"] == "304":
            return 304, None, etag
        return 200, doc, '"etag-1"'
    W._UPDATE_CACHE, W._fetch_latest, W._SLOT_DIR = d / "update_check.json", fake_fetch, d
    W._platform_key = lambda: "windows"
    try:
        def age(seconds):                   # pretend the last check was this long ago
            c = json.loads(W._UPDATE_CACHE.read_text())
            c["checked_at"] = time.time() - seconds
            W._UPDATE_CACHE.write_text(json.dumps(c))
        # what a 1.8.2 engine left behind (GitHub releases): never reused
        W._UPDATE_CACHE.write_text(json.dumps({"prefix": "win-v", "checked_at": time.time(),
                                               "latest": {"version": "1.8.1"}}))
        r = W.update_check()
        check("first check reads latest.json once (a 1.8.2 GitHub cache is not reused)",
              len(calls) == 1 and r["cached"] is False)
        check("takes this platform's entry: version, URL, size, SHA-256 (Windows 1.9.0, not the Mac's 1.8.9)",
              (r["version"], r["url"], r["size"], r["sha256"]) == ("1.9.0", R2 + "colourMatik-windows-setup.exe", 7, "cd"),
              f"(got {r})")
        W.update_check(); W.update_check(); W.update_check(force=1)
        check("panel opens and a click within 10 minutes use the cache", len(calls) == 1)
        age(11 * 60)
        W.update_check()
        check("an automatic check still waits for the day", len(calls) == 1)
        W.update_check(force=1)
        check("a click after 10 minutes refreshes, conditionally (If-None-Match)",
              len(calls) == 2 and calls[-1] == '"etag-1"')
        age(25 * 3600); mode["reply"] = "304"
        r = W.update_check()
        check("after a day the automatic check refreshes; 304 keeps the known release",
              len(calls) == 3 and r["version"] == "1.9.0" and r["cached"] is False)
        age(25 * 3600); mode["reply"] = "fail"
        r = W.update_check(); W.update_check(); W.update_check()
        check("a failed check keeps the last known release", r["version"] == "1.9.0" and r["error"])
        check("a failed check is not retried on every panel open", len(calls) == 4)
        W._UPDATE_CACHE.unlink()
        r = W.update_check()
        check("offline with nothing known -> ok:false (panel says 'Check failed')",
              r["ok"] is False and r["version"] is None and len(calls) == 5)
        W._platform_key = lambda: "mac"; mode["reply"] = "ok"
        r = W.update_check()
        check("a Mac engine reads the mac entry (a Windows cache is not reused)",
              r["version"] == "1.8.9" and len(calls) == 6)
        # Only a file on our own server counts, and a broken entry is no update.
        bad = [{"windows": {**doc["windows"], "url": "https://github.com/x/colourMatik-windows-setup.exe"}},
               {"windows": {**doc["windows"], "version": "1.9"}}, {"windows": "1.9.0"}, [], None]
        got = [W._release_for(b, "windows") for b in bad]
        check("an entry off releases.catheadai.com, a bad version or a malformed file is ignored",
              got == [None] * len(bad), f"({got})")
        top = W._release_for({"version": "2.0.1", "windows": {"url": R2 + "a.exe"}}, "windows")
        check("an entry without its own version takes the top-level one", top and top["version"] == "2.0.1")
    finally:
        W._UPDATE_CACHE, W._fetch_latest, W._platform_key, W._SLOT_DIR = saved

    # The real request: our server, honest User-Agent, conditional.
    seen = {}

    class Resp:
        status = 200
        headers = {"ETag": '"e2"'}
        def read(self): return b"{}"
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=None, context=None):
        seen["url"], seen["headers"] = req.full_url, {k.lower(): v for k, v in req.header_items()}
        if seen["headers"].get("if-none-match"):
            raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", {}, None)
        return Resp()
    real = urllib.request.urlopen
    urllib.request.urlopen = fake_urlopen
    try:
        st, body, etag = W._fetch_latest()
        ua = seen["headers"].get("user-agent", "")
        check("reads releases.catheadai.com/colourmatik/latest.json (not GitHub)", seen["url"] == R2 + "latest.json")
        check("User-Agent names colourMatik, not a browser",
              ua.startswith("colourMatik-engine/") and "mozilla" not in ua.lower(), f"(UA {ua!r})")
        st2, body2, etag2 = W._fetch_latest('"e2"')
        check("304 Not Modified is an answer, not an error", (st, etag, st2, body2, etag2) == (200, '"e2"', 304, None, '"e2"'))
    finally:
        urllib.request.urlopen = real


def test_github_policy():
    """Download rules, enforced on the shipped files: installing never
    downloads from GitHub (no source archives, no raw files, no git); updates
    come from our own server (releases.catheadai.com, R2) - latest.json, then
    the one installer it names, checked against its size and SHA-256 - with an
    honest User-Agent and never touch GitHub; the panels leave all of it to the
    engine; and CI has no scheduled or push-triggered builds."""
    print("\n=== 10. Download policy: R2, never GitHub at run time ===")
    import re
    root = Path(__file__).resolve().parents[1]
    shipped = ["windows/install-windows.ps1", "windows/fetch-latest.ps1",
               "windows/update-windows.cmd", "windows/keep-port.ps1", "windows/install-effect.ps1", "windows/install-panel.ps1",
               "windows/setup.ps1", "windows/diag.ps1", "windows/setup/colourMatik.nsi",
               "windows/setup/build-setup.ps1", "mac/app/install-mac.sh", "mac/app/build-app.sh",
               "update.command", "install-panel.sh", "install-effect.sh",
               "colourmatik-uxp/main.js", "colourmatik-cep/client/main.js", "colourmatik/webapp.py"]
    forbidden = {"a source archive": r"archive/refs/|codeload\.github\.com|/zipball/|/tarball/",
                 "a raw file": r"raw\.githubusercontent\.com",
                 "a browser download link": r"releases/download/|releases/latest/download|browser_download_url"}
    for rel_path in shipped:
        text = (root / rel_path).read_text(encoding="utf-8", errors="replace")
        for what, pat in forbidden.items():
            hits = [ln.strip() for ln in text.splitlines() if re.search(pat, ln)]
            check(f"{rel_path}: never downloads {what}", not hits, f"({hits[:2]})")
    for rel_path in ["windows/install-windows.ps1", "windows/fetch-latest.ps1", "windows/update-windows.cmd",
                     "windows/setup/colourMatik.nsi", "mac/app/install-mac.sh", "update.command"]:
        text = (root / rel_path).read_text(encoding="utf-8", errors="replace")
        hits = [ln.strip() for ln in text.splitlines()
                if re.search(r"\bgit\s+(-C\s+\S+\s+)?(pull|clone|fetch)\b", ln) and not ln.lstrip().startswith(("#", "rem ", ";"))]
        check(f"{rel_path}: no git pull/clone/fetch", not hits, f"({hits[:2]})")
    for rel_path, request, own_ua, sha in [
            ("windows/fetch-latest.ps1", r"Invoke-(WebRequest|RestMethod)\b", r"-UserAgent \$ua\b", "Get-FileHash $SetupExe -Algorithm SHA256"),
            ("update.command", r"\bcurl\b", r'-A "\$UA"', "shasum -a 256")]:
        text = (root / rel_path).read_text(encoding="utf-8", errors="replace")
        code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
        requests = [ln.strip() for ln in code if re.search(request, ln)]
        check(f"{rel_path}: updates from releases.catheadai.com/colourmatik/latest.json, checking size and SHA-256",
              "https://releases.catheadai.com/colourmatik/latest.json" in text and sha in text)
        check(f"{rel_path}: never contacts GitHub", not [ln for ln in code if "github" in ln.lower()])
        check(f"{rel_path}: every request sends its own User-Agent, never a browser's",
              requests and all(re.search(own_ua, ln) for ln in requests) and "colourMatik-updater/" in text
              and not any("mozilla" in ln.lower() for ln in code), f"({len(requests)} requests)")
    engine = [ln for ln in (root / "colourmatik" / "webapp.py").read_text(encoding="utf-8").splitlines()
              if not ln.lstrip().startswith("#")]
    check("engine: its update check reads releases.catheadai.com, never GitHub",
          any("https://releases.catheadai.com/colourmatik/latest.json" in ln for ln in engine)
          and not [ln for ln in engine if "github.com" in ln])
    for js in ["colourmatik-uxp/main.js", "colourmatik-cep/client/main.js"]:
        text = (root / js).read_text(encoding="utf-8")
        urls = set(re.findall(r"https?://[A-Za-z0-9.\-]+", text)) - {"http://127.0.0.1", "https://catheadai.com"}
        check(f"{js}: talks only to the local engine (and opens the site)", not urls, f"({sorted(urls)})")
    wf_dir = root / ".github" / "workflows"
    for wf in sorted(wf_dir.glob("*.y*ml")):
        text = wf.read_text(encoding="utf-8")
        check(f"{wf.name}: no scheduled (cron) runs", not re.search(r"^\s*(schedule|- cron)\s*:", text, re.M))
        on = re.search(r"^on:\s*\n((?:[ \t]+.*\n|\s*\n)*)", text, re.M)
        triggers = re.findall(r"^  (\w[\w-]*):", on.group(1), re.M) if on else []
        push = re.search(r"^  push:\s*\n((?:    .*\n)*)", on.group(1), re.M) if on else None
        push_ok = push is None or set(re.findall(r"^    (\w[\w-]*):", push.group(1), re.M)) <= {"tags"}
        check(f"{wf.name}: builds only by hand or on a tag",
              on is not None and set(triggers) <= {"workflow_dispatch", "push"} and push_ok, f"(triggers {triggers})")


def test_windows_desktop_user():
    """Setup and the updater run with admin rights, on a standard account with
    ANOTHER administrator's: until 2.0.1 the engine went into that person's
    profile and was gone after a restart, and an engine started from the admin
    side never saw the user's network drives. tests/windows_user_test.ps1 does it
    for real with two accounts; these guard what every step depends on."""
    import os
    print("\n=== 12b. Windows: everything lands with the person at the desktop ===")
    root = Path(__file__).resolve().parents[1]
    rd = lambda p: (root / p).read_text(encoding="utf-8")
    for f in ("install-windows", "install-panel", "install-effect", "start-for-user"):
        t = rd(f"windows/{f}.ps1")
        check(f"{f}.ps1 asks who the person at the desktop is", 'desktop-user.ps1")' in t and "Get-DesktopUser" in t)
        check(f"{f}.ps1 guesses no profile folder", '"Users"' not in t and "HKCU" not in t and 'GetFolderPath("' not in t)
    kp, st, up = rd("windows/keeper.py"), rd("windows/start-for-user.ps1"), rd("windows/update-windows.cmd")
    main = kp[kp.index("def main("):]
    check("a keeper with admin rights hands over before it takes the lock, and never hands over twice",
          main.index('if how != "--asuser" and') < main.index('"start-for-user.ps1"') < main.index("keep()")
          and '--handover' in st and "-RunLevel Limited" in st)
    check("the task that starts it runs on battery, without a time limit, at normal priority",
          all(x in st for x in ("-AllowStartIfOnBatteries", "-DontStopIfGoingOnBatteries", "-ExecutionTimeLimit ([TimeSpan]::Zero)", "-Priority 4")))
    check("an update approved by another administrator writes where the panel looks",
          up.index('set "APPDATA=%%~fi') < up.index('set "CMKPROG=%APPDATA%'))
    check("an install in the administrator's folder is moved to its user once, never in a loop",
          st.index("-not $env:COLOURMATIK_MOVED") < st.index('$env:COLOURMATIK_MOVED = "1"') < st.index("install-windows.ps1") < st.index("Register-ScheduledTask"))
    import subprocess, tempfile, site
    tmp = Path(tempfile.mkdtemp(prefix="cmk-user-")); env = {**os.environ, "PYTHONUSERBASE": str(tmp)}; env.pop("PYTHONNOUSERSITE", None)
    where = Path(subprocess.run([sys.executable, "-c", "import site; print(site.getusersitepackages())"], env=env, capture_output=True, text=True).stdout.strip())
    (where / "numpy").mkdir(parents=True); (where / "numpy/__init__.py").write_text("raise ImportError('mine')")
    code = "import site, sys; site.ENABLE_USER_SITE = True; sys.path.insert(1, site.getusersitepackages()); import colourmatik.lut; print('ok')"
    r = subprocess.run([sys.executable, "-W", "ignore", "-c", code], env=env, cwd=root, capture_output=True, text=True)
    check("a NumPy the user installed for themselves does not reach the engine", "ok" in r.stdout, f"({r.stderr[-120:]})")
    from colourmatik import webapp as W
    check("a user folder the effect can read brings no warning", W._effect_can_read("C:\\\\Users\\\\Tom & Ann" if os.name == "nt" else "/Users/Şevki"))
    odd = [p.name for p in sorted((root / "windows").iterdir()) if p.suffix in (".ps1", ".cmd", ".vbs", ".py") and not p.read_bytes().isascii()]
    check("every Windows script is plain ASCII (PowerShell 5.1 reads them as ANSI)", not odd, f"({odd})")


def test_windows_update_log():
    """The Windows updater logs every step - the PowerShell ones too - to
    update.log with no window, in the engine-started and the self-elevated
    run; the engine it restarts inherits none of its variables; a declined
    admin prompt reaches the panel at once as FAIL|reason and "retry" starts a
    new update; and an older updater still running update-windows.cmd IN PLACE
    (its engine had inherited CMK_RELAUNCHED=1) resumes inside the landing
    strip, not mid-line."""
    print("\n=== 11. Windows updater: every step logs; a declined prompt fails fast; old updaters land safely ===")
    import os, re, shutil, subprocess, tempfile, time, uuid
    root = Path(__file__).resolve().parents[1]
    text = (root / "windows" / "update-windows.cmd").read_bytes().replace(b"\r\n", b"\n")
    # Where an in-place 1.8.1 / 1.8.2 updater resumes reading once its download
    # has replaced the file. 1.8.2 installs (CRLF from the Setup, LF from the
    # 1.8.1 main.zip migration) get the new file from the Setup: CRLF. 1.8.1
    # installs (LF or CRLF; zip or git path) get it from main.zip: LF.
    resume = {b"\r\n": [1919, 1957, 1958], b"\n": [1916, 2033, 2076]}
    fetch = b'powershell -NoProfile -ExecutionPolicy Bypass -File "%CMK_HOME%fetch-latest.ps1" -Dest "%CD%"'
    form = {b"\r\n": "CRLF", b"\n": "LF"}
    for eol, offsets in resume.items():
        data = text.replace(b"\n", eol)
        start = data.index(fetch) + len(fetch) + len(eol)
        end = start
        while re.match(rb":+" + re.escape(eol), data[end:]):
            end = data.index(eol, end) + len(eol)
        check(f"update-windows.cmd ({form[eol]}): every old in-place resume point is in the landing strip",
              all(start <= o < end for o in offsets), f"(strip [{start}, {end}), resume points {offsets})")
    check("the elevated copy is told /elevated and never asks for elevation again",
          b" /silent /elevated{0}' -f [char]34,$env:CMKF) -Verb RunAs" in text and b'if errorlevel 1 if not "%~2"=="/elevated" (' in text)
    check("a failed elevation request (a declined admin prompt) goes to :no_admin, never on to the update",
          b"  if errorlevel 1 goto :no_admin\n  exit /b\n)\n" in text and b"\n:no_admin\n" in text)
    if os.name != "nt":
        print("  (the rest runs the real update-windows.cmd: Windows only)")
        return

    # Resuming at each of those points runs straight into the download check,
    # the download's errorlevel intact.
    tmp = Path(tempfile.mkdtemp(prefix="cmk-upd-test-"))
    try:
        (tmp / "wrap.cmd").write_bytes(b'@echo off\r\ncmd /c exit 7\r\ncall "%~dp0rest.cmd"\r\n')
        for eol, offsets in resume.items():
            data = text.replace(b"\n", eol)
            stop = data.index(b"if errorlevel 1 (" + eol, data.index(fetch))
            outs = set()
            for o in offsets:
                (tmp / "rest.cmd").write_bytes(data[o:stop] + b"echo LANDED %errorlevel%" + eol)
                outs.add(subprocess.run(["cmd", "/c", str(tmp / "wrap.cmd")], capture_output=True,
                                        text=True).stdout.strip())
            check(f"{form[eol]}: an old updater resuming there reaches the download check, errorlevel intact",
                  outs == {"LANDED 7"}, f"({sorted(outs)})")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # The real script in a sandbox install: stub steps that print to stdout and
    # stderr and fail, a stub engine restart that records the CMK* variables it
    # inherited. Never stops a real engine, never asks for admin (no UAC prompt
    # in a test run), never writes the real %APPDATA%.
    from colourmatik import webapp as W
    sb = Path(tempfile.mkdtemp(prefix="cmk & (upd) test-"))      # as in C:\\Users\\Tom & Ann (work)
    win, data_dir = sb / "app" / "windows", sb / "appdata" / "colourMatik"
    win.mkdir(parents=True); data_dir.mkdir(parents=True); (sb / "temp").mkdir()
    script, kill, admin = text.replace(b"\n", b"\r\n"), b"'colourmatik.webapp'", b"net session >nul 2>&1"
    sandboxable = script.count(kill) == 1 and script.count(admin) == 1
    check("the test can sandbox update-windows.cmd (its engine kill and admin check are where it expects)", sandboxable)
    if not sandboxable:             # never run it against the real engine, never prompt for admin
        shutil.rmtree(sb, ignore_errors=True)
        return
    script = script.replace(kill, b"'" + uuid.uuid4().hex[:18].encode() + b"'")
    (win / "update-windows.cmd").write_bytes(script.replace(admin, b"ver >nul"))
    (win / "fetch-latest.ps1").write_text(
        'param([string]$Dest)\nAdd-Type -Namespace W -Name K -MemberDefinition \'[DllImport("kernel32.dll")] public static extern '
        'System.IntPtr GetConsoleWindow(); [DllImport("user32.dll")] public static extern bool IsWindowVisible(System.IntPtr h);\'\n'
        '$w = [W.K]::GetConsoleWindow()\n"visible=" + ($w -ne [IntPtr]::Zero -and [W.K]::IsWindowVisible($w)) | '
        'Out-File -Append -Encoding ascii (Join-Path $PSScriptRoot "..\\..\\window.txt")\n'
        'Write-Host "==> Looking up the newest colourMatik release..."\n'
        '[Console]::Error.WriteLine("stub fetch: stderr line")\n', encoding="utf-8")
    (win / "setup.ps1").write_text('cmd /c echo stub setup: native child output\nWrite-Error "stub setup: an error"\n', encoding="utf-8")
    (win / "install-panel.ps1").write_text('Write-Output "stub panel: installed"\n', encoding="utf-8")
    (win / "switch-runtime.ps1").write_text('Write-Output "stub switch-runtime"\n', encoding="utf-8")
    (win / "install-effect.ps1").write_text('$ErrorActionPreference = "Stop"\nthrow "stub effect: access denied"\n', encoding="utf-8")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(sb / "app" / ".venv")], check=True)
    (win / "keeper.py").write_text(
        'import os\ns = ";".join(k for k in os.environ if k.upper().startswith("CMK"))\n'
        'with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "restart.txt"), "a") as f:\n'
        '    f.write("[" + s + "]\\n")\n', encoding="utf-8")
    prog, log = data_dir / "update_progress", data_dir / "update.log"

    def finished(timeout=120, ends=("100|", "FAIL|")):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if prog.read_text().startswith(ends):
                    time.sleep(1.0)
                    return True
            except OSError:
                pass
            time.sleep(0.25)
        return False

    saved_env, saved_popen, saved_dir = dict(os.environ), subprocess.Popen, W._SLOT_DIR
    launched, starts = {}, []

    def popen(args, **kw):          # the engine's own launch, pointed at the sandbox
        launched.update(kw)
        starts.append(args)
        real = str(root / "windows" / "update-windows.cmd")
        assert real in args, args
        return saved_popen(args.replace(real, str(win / "update-windows.cmd")), **{**kw, "cwd": str(sb / "app")})
    try:
        for k in [k for k in os.environ if k.upper().startswith("CMK")]:
            del os.environ[k]
        os.environ.update({"APPDATA": str(sb / "appdata"), "TEMP": str(sb / "temp"), "TMP": str(sb / "temp")})
        subprocess.Popen, W._SLOT_DIR = popen, data_dir
        W.__dict__.pop("_UPDATE_STARTED_AT", None)
        r = W.update_now()
        subprocess.Popen = saved_popen
        flags = launched.get("creationflags", 0)
        check("engine: the updater gets a console with no window, not DETACHED_PROCESS",
              r.get("started") and flags & 0x08000000 and not flags & 0x00000008, f"(flags {flags:#x})")
        done = finished()
        out = log.read_text(errors="replace") if log.exists() else ""
        check("engine-started update: PowerShell steps' output and errors reach update.log",
              done and all(s in out for s in ["==> Updating colourMatik...", "==> Looking up the newest colourMatik release...",
                                              "stub fetch: stderr line", "stub setup: native child output", "stub setup: an error",
                                              "stub panel: installed", "stub effect: access denied", "==> Updated."]),
              f"(log: {out[-300:]!r})")
        restarts = (sb / "restart.txt").read_text().split() if (sb / "restart.txt").exists() else []
        windows = (sb / "window.txt").read_text().split() if (sb / "window.txt").exists() else []
        check("engine-started update: no visible window; the restarted engine inherits no CMK* variable",
              windows == ["visible=False"] and restarts == ["[]"], f"({windows}, {restarts})")

        # The self-elevated copy - started the way the elevation request starts
        # it, minus the prompt - has to write update.log itself, and waits while
        # another process (the window that asked for admin) still holds it.
        prog.write_text("2|Starting the update")
        hold = open(log, "ab")
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Start-Process cmd ('/s /c {0}{0}%s{0} /silent /elevated{0}' -f [char]34) -WindowStyle Hidden"
                        % (win / "update-windows.cmd")], check=True)
        time.sleep(2.0)
        held = log.read_text(errors="replace")
        hold.close()
        done = finished()
        out = log.read_text(errors="replace")[len(held):]
        check("self-elevated update: waits for update.log, then logs every step there",
              done and "==> Looking up the newest colourMatik release..." in out and "stub effect: access denied" in out
              and "==> Updated." in out, f"(appended: {out[-300:]!r})")
        restarts = (sb / "restart.txt").read_text().split() if (sb / "restart.txt").exists() else []
        windows = (sb / "window.txt").read_text().split() if (sb / "window.txt").exists() else []
        check("self-elevated update: hidden window; the restarted engine inherits no CMK* variable",
              windows == ["visible=False"] * 2 and restarts == ["[]"] * 2, f"({windows}, {restarts})")

        # The admin prompt, from the engine's launch on. The admin check fails
        # and the real Start-Process gets another verb instead of RunAs, so a
        # test run never shows a prompt: "open" succeeds like an approved
        # prompt (its copy is not elevated; the stub steps don't mind), and an
        # unknown verb fails just as a declined prompt does (same error, exit
        # code 1). Declined, nothing may run and the panel must hear it at once
        # (FAIL|reason) - its bar used to wait 15 minutes, then say "timed
        # out". "retry" must then start a new update rather than get the old
        # FAIL back, while a second panel still joins an update that is running.
        runas = b"-Verb RunAs -WindowStyle Hidden"
        check("the test can stand in for the admin prompt (its RunAs is where it expects)", script.count(runas) == 1)
        if script.count(runas) == 1:
            def click_update():             # the panel's Update button, launched into the sandbox
                subprocess.Popen = popen
                try:
                    r = W.update_now()
                finally:
                    subprocess.Popen = saved_popen
                return r if isinstance(r, dict) else {"error": bytes(r.body).decode(errors="replace")}

            def through_prompt(verb, ends):
                (win / "update-windows.cmd").write_bytes(
                    script.replace(admin, b"cmd /c exit 1").replace(runas, b"-Verb " + verb + b" -WindowStyle Hidden"))
                held = log.read_text(errors="replace")
                W.__dict__.pop("_UPDATE_STARTED_AT", None)      # a fresh engine, as after an update
                r, t0 = click_update(), time.time()
                done = finished(ends=ends)
                return r, done, time.time() - t0, log.read_text(errors="replace")[len(held):]

            r, done, took, out = through_prompt(b"open", ("100|",))
            check("approved admin prompt: no FAIL; the copy it starts runs the update to the end",
                  r.get("started") and done and "admin approval was not given" not in out and "==> Updated." in out,
                  f"({r}, log: {out[-200:]!r})")
            steps = lambda: [(sb / f).read_bytes() if (sb / f).exists() else b"" for f in ("window.txt", "restart.txt")]
            ran = steps()
            r, done, took, out = through_prompt(b"cmkDeclined", ("FAIL|",))
            p = W.update_progress()
            check("declined admin prompt: the panel gets FAIL with the reason at once; no step ran",
                  r.get("started") and done and p.get("failed") and "admin approval was not given" in p.get("msg", "")
                  and steps() == ran, f"({p}, {took:.1f} s)")
            check("declined admin prompt: update.log has PowerShell's error and the reason",
                  "Start-Process" in out and "==> Windows admin approval was not given" in out, f"(log: {out[-300:]!r})")
            n = len(starts)
            retry = click_update()
            again = finished(ends=("FAIL|",))
            prog.write_text("25|Refreshing the engine")          # as if that new update were running now
            joined = click_update()
            check("after a FAIL, retry starts a new update; while one runs, a second panel joins it",
                  retry.get("started") and not retry.get("already") and again and joined.get("already")
                  and len(starts) == n + 1, f"({len(starts) - n} new updater(s); retry {retry}, then {joined})")
            if len(starts) > n + 1:
                finished()                                        # one started after all: let it end first
    finally:
        subprocess.Popen, W._SLOT_DIR = saved_popen, saved_dir
        W.__dict__.pop("_UPDATE_STARTED_AT", None)
        os.environ.clear(); os.environ.update(saved_env)
        shutil.rmtree(sb, ignore_errors=True)


def _room(h=720, w=1280, seed=3):
    """A drawn room: striped wall, window, lamp, picture, table with things on
    it, a person. Enough different things to be recognised from two framings."""
    import cv2
    rng = np.random.default_rng(seed)
    a = np.empty((h, w, 3), np.float32)
    a[:] = np.linspace([.40, .47, .48], [.30, .36, .38], w)[None].astype(np.float32)
    a[:, ::48] *= 0.93
    a[int(h * .72):] = [.36, .25, .17]                                        # floor
    r = lambda x0, y0, x1, y1, c: cv2.rectangle(a, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), c, -1)
    e = lambda x, y, rx, ry, c: cv2.ellipse(a, (int(x * w), int(y * h)), (int(rx * w), int(ry * w)), 0, 0, 360, c, -1, cv2.LINE_AA)
    r(.05, .10, .24, .52, (.86, .80, .68)); r(.07, .13, .14, .30, (.62, .76, .90)); r(.15, .13, .22, .30, (.62, .76, .90)); r(.07, .32, .22, .49, (.55, .70, .84))
    r(.70, .12, .88, .40, (.30, .20, .12)); r(.72, .15, .86, .37, (.75, .62, .35)); e(.79, .27, .04, .03, (.60, .20, .18))
    e(.47, .13, .07, .035, (.75, .16, .13)); r(.466, 0, .474, .08, (.1, .1, .1)); e(.47, .165, .05, .012, (.98, .90, .62))   # lamp
    r(.28, .62, .74, .67, (.55, .36, .20)); r(.31, .67, .33, .95, (.42, .27, .15)); r(.69, .67, .71, .95, (.42, .27, .15))   # table
    e(.38, .60, .03, .012, (.92, .92, .90)); r(.58, .52, .61, .62, (.20, .42, .24)); e(.66, .59, .015, .018, (.80, .45, .12))
    r(.43, .40, .55, .62, (.32, .14, .17)); e(.49, .32, .034, .050, (.74, .53, .42)); e(.49, .275, .036, .028, (.16, .11, .08))   # person
    e(.478, .315, .004, .003, (.1, .08, .07)); e(.502, .315, .004, .003, (.1, .08, .07)); e(.49, .355, .010, .003, (.55, .25, .22))
    a += cv2.GaussianBlur(rng.normal(0, .05, (h, w, 1)).astype(np.float32), (0, 0), 1.2)[..., None]
    return np.clip(cv2.GaussianBlur(a, (0, 0), 0.8), 0, 1)


def test_scene_match():
    """2.0's matcher: the same things get the same colour, whatever share of
    the frame they fill. Statistics matching (1.x) was often worse than
    doing nothing on real shots of one set, because framing changes shares."""
    print("\n=== 18. Scene match: object to object, never blotchy ===")
    from colourmatik import scene as sc
    from colourmatik.match import match_shots
    from colourmatik import webapp as W
    check("the vision model, the network and their licence ship with the engine",
          sc.available() and (sc._DIR / "LICENSE-dinov2").exists())
    room = _room()
    wide, close = room, room[150:560, 380:1110]                               # two framings of one room
    err = lambda a, b: float(np.linalg.norm(sc.oklab(a) - sc.oklab(b), axis=-1).mean() * 100)
    dec = lambda x: np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4)
    enc = lambda x: np.where(x <= .0031308, x * 12.92, 1.055 * np.maximum(x, 1e-9) ** (1 / 2.4) - .055)
    grades = {"already matched": lambda x: x,
              "warmer": lambda x: enc(np.clip(dec(x) * [1.22, 1.0, .78], 0, 1)),
              "a stop darker": lambda x: enc(dec(x) * .5),
              "flat": lambda x: .14 + .66 * x,
              "less colour": lambda x: (x @ [.2126, .7152, .0722])[..., None] * .5 + x * .5}
    steep = 0.0
    for name, g in grades.items():
        t = np.clip(g(close.astype(np.float64)), 0, 1).astype(np.float32)
        r = match_shots(t, wide, size=33)
        before, after = err(t, close), err(apply_lut(t, r.lut), close)
        steep = max(steep, max(float(np.abs(np.diff(r.lut, axis=k)).max()) * 32 for k in range(3)))
        if name == "already matched":
            check("a shot that already matches is left alone", after < 2.5, f"(moved by {after:.2f}; the 1.x engine moved real ones by 3.7)")
        else:
            check(f"{name}: comes back to the reference", after < 0.62 * before and r.method == "scene", f"({before:.2f} -> {after:.2f})")
    grey = lambda x: np.repeat((x @ np.float32([.2126, .7152, .0722]))[..., None], 3, -1).astype(np.float32)
    bw = apply_lut(close, match_shots(close, grey(wide), size=33).lut)
    check("a black-and-white reference gives black and white", float(np.ptp(bw, axis=-1).max()) < 0.01, f"(most colour left {float(np.ptp(bw, axis=-1).max()):.3f})")
    check("a ten-number grade is smooth everywhere: it cannot paint blotches", steep < 12, f"(steepest {steep:.1f}x)")
    t = np.clip(grades["warmer"](room.astype(np.float64)), 0, 1).astype(np.float32)
    r = match_shots(t, room, size=33)
    check("a clip and its graded copy are recognised and matched pixel by pixel", r.info["kind"] == "same frame" and err(apply_lut(t, r.lut), room) < 0.6,
          f"({r.info['kind']}, {err(t, room):.2f} -> {err(apply_lut(t, r.lut), room):.2f})")
    check("two framings of one room are NOT called the same frame", sc.registered(close, wide) < .6 and sc.registered(close, room[170:580, 420:1150]) < .8)
    for tf in ("SLog3", "LogC4"):
        I = sc.controls_lut(np.zeros(10), tf, 17); ax = np.linspace(0, 1, 17)
        check(f"{tf}: doing nothing changes nothing", np.abs(I - np.stack(np.meshgrid(ax, ax, ax, indexing="ij"), -1)).max() < 1e-3)
    # what a second pair of eyes found in 2.0.1 (27 Dec 2026)
    real_run, real_fit = sc._run, sc._fit
    try:        # two answers that contradict each other: neither may be used, nor their mean
        sc._run = lambda *a: (np.array([0, 0, 0, 3., 0, 0, 1., 0, 0, -3.]), 1.0, .7, .7); sc._fit = lambda *a: np.array([1.5, 3., 1., 0, 0, 0, -1., 0, 0, 1.])
        q = match_shots(close, room[150:560, 200:930], size=17)
    finally:
        sc._run, sc._fit = real_run, real_fit
    check("two answers that contradict each other: the clip is left alone, and the panel is told", q.info["sure"] == 0 and q.info["changed"] < .1 and q.info["confidence"] == "low",
          f"({q.info['apart']} apart, sure {q.info['sure']})")
    try:        # an answer that would turn day into night, about shots that are not of the same things - and about the same room
        night = np.array([-9., 0, 0, -2., 0, 0, 0, 0, 0, 0]); got = []
        for like in (.66, .85):
            sc._run = lambda *a: (night, 1.0, like, like); sc._fit = lambda *a: night.copy()
            got.append(match_shots(close, room[150:560, 200:930], size=17).info)
    finally:
        sc._run, sc._fit = real_run, real_fit
    check("a very large correction is held back when only one answer asks for it, and the panel is told", 9 < got[0]["changed"] < 13.5 and got[0]["sure"] < 1 and got[0]["confidence"] == "low",
          f"(changed {got[0]['changed']}, sure {got[0]['sure']})")
    check("...and made when both do, about the same room", got[1]["changed"] > 25 and got[1]["sure"] == 1, f"(changed {got[1]['changed']}, sure {got[1]['sure']})")
    t = np.clip(enc(dec(close.astype(np.float64)) * .25), 0, 1).astype(np.float32); r = match_shots(t, wide, size=33); after = err(apply_lut(t, r.lut), close)
    check("two stops too dark comes back in full", after < 4 and r.info["sure"] == 1, f"({err(t, close):.1f} -> {after:.1f})")
    small = room * ((((yy0 := np.mgrid[:720, :1280])[0] / 720 - .5) / .25) ** 2 + ((yy0[1] / 1280 - .5) / .16) ** 2 < 1)[..., None].astype(np.float32)
    r = match_shots(np.clip(enc(dec(small.astype(np.float64)) * .5), 0, 1).astype(np.float32), wide, size=17)
    check("a small subject on black that did change is not called unchanged", r.info["changed"] > .7 or r.info["sure"] < 1, f"(changed {r.info['changed']}, like {r.info['likeness']})")
    check("frames of a few pixels are matched without an error", match_shots(close[:6, :6], wide[:5, :7], size=17).info["sure"] == 0)
    u = np.array([-2., 0, 0, 1., 0, 0, .5, 0, 0, 0]); free, kept = sc.controls_lut(u, size=17), sc.controls_lut(u, size=17, white=1., black=1.)
    check("a blown-out sky goes half the way, the black of a cut-out stays black", kept[-1, -1, -1].min() > .5 * (1 + free[-1, -1, -1].max()) - .01 and kept[0, 0, 0].max() < 1e-6 < free[0, 0, 0].max()
          and np.abs(kept - free)[4:11, 4:11, 4:11].max() < 1e-9 and np.diff(kept[np.arange(17), np.arange(17), np.arange(17)], axis=0).min() > 0)
    yy, xx = np.mgrid[:720, :1280]; cut = room * ((((yy / 720 - .5) / .3) ** 2 + ((xx / 1280 - .5) / .25) ** 2) < 1)[..., None].astype(np.float32)
    for name in ("a stop darker", "flat"):
        t = (np.round(np.clip(grades[name](cut.astype(np.float64)), 0, 1) * 255) / 255).astype(np.float32); r = match_shots(t, cut); o = apply_lut(t, r.lut)
        check(f"a subject on black and its graded copy ({name}): exact, not crushed", r.info["kind"] == "same frame" and np.abs(o - cut).mean() * 255 < 3, f"({np.abs(o - cut).mean() * 255:.2f} of 255 off, {r.method})")
    from colourmatik import colorspace as cs
    ramp = np.linspace(.05, .95, 400); g = lambda x, top: sc.apply_trims(x, {"exposure": 50}, top)
    up = sc._through(np.repeat(ramp[:, None], 3, 1), g, "SLog3")[:, 0]
    check("log: half a stop is half a stop, also in the sun (no cliff below white)", np.abs((up - ramp)[ramp > .5] - .0385).max() < .004 and np.diff(up).max() / np.diff(ramp).max() < 1.6, f"({(up - ramp)[[200, 300, 399]].round(3)})")
    logc = cs.encode(dec(np.clip(close, 0, 1).astype(np.float64)), "SLog3").astype(np.float32); fin = np.clip(wide * 1.5 - .4, 0, 1)
    check("a finished picture is told from log footage", sc.looks_finished(fin, "SLog3") and not sc.looks_finished(logc, "SLog3") and not sc.looks_finished(np.clip((logc * 1023 - 64) / 876, 0, 1), "SLog3") and not sc.looks_finished(fin, "sRGB"))
    a, b = match_shots(logc, fin, tf="SLog3", size=17), match_shots(np.clip(close * 1.5 - .4, 0, 1), wide, tf="SLog3", size=17)
    check("a finished clip that was called log is matched as what it is, and that is said", b.tf == "sRGB" and "Camera format" in b.info["notice"] and a.tf == "SLog3" and a.out_tf == "sRGB" and "finished" in a.info["notice"])
    dark = lambda x: np.clip(x * 1.5 - .4, 0, 1); a = match_shots(logc, fin, tf="SLog3", size=65); o = apply_lut(logc, a.lut)
    check("a log clip with a finished reference comes out finished, like the reference", err(o, dark(close)) < .45 * err(logc, dark(close)), f"({err(logc, dark(close)):.1f} -> {err(o, dark(close)):.1f})")
    both = match_shots(logc, cs.encode(dec(np.clip(wide * 1.0, 0, 1).astype(np.float64)) * 1.6, "SLog3").astype(np.float32), tf="SLog3", size=17)
    check("two log clips stay log", both.out_tf is None and "notice" not in both.info)
    toned = (grey(wide) * [1, .95, .88]).astype(np.float32); k = apply_lut(close, match_shots(close, toned, size=33).lut)
    check("a toned black-and-white reference counts as black and white, a dull colour one does not", float(np.ptp(k, axis=-1).max()) < .01 and sc._bw(toned[::30, ::30].reshape(-1, 3), .7) and not sc._bw((grey(wide) * .85 + wide * .15)[::30, ::30].reshape(-1, 3), .7))
    half = (grey(wide) * (np.arange(1280) < 700)[:, None])[::30, ::30].reshape(-1, 3)
    check("smoke or a title on black asks a different shot for nothing; a night scene in black and white does ask the same place", not sc._bw(half, .5) and sc._bw(half, .7))
    vivid = np.clip(close + (close - grey(close)) * 1.5, 0, 1); k = apply_lut(vivid, match_shots(vivid, grey(wide), size=33).lut)
    check("a black-and-white reference takes all colour from a vivid clip too", float(np.ptp(k, axis=-1).max()) < .01, f"({float(np.ptp(k, axis=-1).max()):.3f})")
    from colourmatik.match import look_lut
    dark = np.clip(room * .25, 0, 1).astype(np.float32); L = look_lut(dark, np.clip(room * .6 + .3, 0, 1).astype(np.float32)); s = L[np.arange(5), np.arange(5), np.arange(5)] * 255
    check("Overall look: the darkest shades stay close together", np.diff(s, axis=0).max() / (255 / 64) < 5.01, f"({s[:, 0].round(1)})")
    a = np.random.default_rng(0).random((500, 3))
    ups = {k: sc.apply_trims(a * .6 + .1, {k: 50}) for k in sc.TRIMS}; base = a * .6 + .1; Y = lambda x: (x @ [.2126, .7152, .0722]).mean()
    check("corrections do what their names say", Y(ups["exposure"]) > Y(base) and (ups["temperature"] - base)[:, 0].mean() > 0 > (ups["temperature"] - base)[:, 2].mean()
          and (ups["tint"] - base)[:, 1].mean() < 0 and ups["contrast"].std() > base.std() and np.ptp(ups["saturation"], axis=1).mean() > np.ptp(base, axis=1).mean()
          and np.allclose(sc.apply_trims(base, {}), base))
    # the panel's path: cards, match, live correction, slot
    import tempfile, shutil
    from PIL import Image
    from fastapi.testclient import TestClient
    d = Path(tempfile.mkdtemp()); saved = W._SLOT_DIR, W._SLOT_COUNTER, W._SLOT_INDEX, W._MATCH_LOG, W._install_lut
    W._SLOT_DIR, W._SLOT_COUNTER, W._SLOT_INDEX, W._MATCH_LOG, W._install_lut = d / "s", d / "s/.next", d / "s/slots.jsonl", d / "m.log", lambda *a, **k: None
    try:
        c = TestClient(W.app, base_url="http://127.0.0.1:8765")
        for n, im in (("wide.png", wide), ("close.png", grades["warmer"](close))):
            Image.fromarray((np.clip(im, 0, 1) * 255 + .5).astype("uint8")).save(d / n)
        f = c.post("/frame", json={"path": str(d / "close.png")}).json()
        im = Image.open(__import__("io").BytesIO(__import__("base64").b64decode(f["img"].split(",")[1])))
        check("/frame: the card picture is always 16:9", f["ok"] and im.size == (480, 270))
        j = c.post("/match_paths", json={"source_path": str(d / "close.png"), "reference_path": str(d / "wide.png"), "mode": "same"}).json()
        check("an older panel's \"Same scene\" no longer compares different framings pixel by pixel", j["ok"] and j["method"] == "scene" and not j["corresponded"],
              f"({j.get('method')}, {j.get('info', {}).get('confidence')})")
        check("the panel gets before / after / reference, a confidence and both looks", all(str(j["views"][k]).startswith("data:image") for k in ("before", "after", "reference"))
              and j["info"]["confidence"] in ("high", "medium", "low") and [l["key"] for l in j["looks"]] == ["scene", "grade"])
        dry = c.post("/effect_lut", json={"rid": j["rid"], "trims": {"exposure": 40}, "dry": True}).json()
        n0 = len(list((d / "s").glob("slot_*.cube"))) if (d / "s").exists() else 0
        wet = c.post("/effect_lut", json={"rid": j["rid"], "trims": {"exposure": 40}}).json()
        check("dragging a slider shows the result without writing a slot; resting writes one", dry["after"].startswith("data:image") and n0 == 0 and wet["ok"]
              and len(list((d / "s").glob("slot_*.cube"))) == 1 and wet["after"] == dry["after"])
        old = [c.post("/effect_lut", json={"rid": j["rid"], k: .4}).json() for k in ("wb", "tone", "color")]
        check("the 1.9.0 panel's WB / Tone / Colour sliders work on this engine (Premiere shows that panel until it restarts)", all(o.get("ok") for o in old), str([o.get("error") for o in old]))
        # Windows writes text in its own code page unless told otherwise: play that here
        lib, wt, rt = (W._LIB_DIR, W._LIB_JSON), Path.write_text, Path.read_text
        W._LIB_DIR, W._LIB_JSON = d / "lib", d / "lib" / "library.json"
        Path.write_text = lambda s, t, encoding=None, *a, **k: wt(s, t, encoding or "cp1252", *a, **k)
        Path.read_text = lambda s, encoding=None, *a, **k: rt(s, encoding or "cp1252", *a, **k)
        try:
            name = "Yeşil gün 日本.png"; shutil.copy(d / "close.png", d / name); (d / "aeframes").mkdir(); shutil.copy(d / "wide.png", d / "aeframes/cmk_1.png")
            m = c.post("/match_paths", json={"source_path": str(d / name), "reference_path": str(d / "wide.png"), "mode": "auto"}).json()
            check("Windows: a clip named in any language can be matched", m.get("ok") and c.post("/effect_lut", json={"rid": m["rid"]}).json().get("ok"), str(m.get("error")))
            s1 = c.post("/library_add", json={"path": str(d / name)}).json(); s2 = c.post("/library_add", json={"path": str(d / "aeframes/cmk_1.png")}).json()
            shutil.rmtree(d / "aeframes")
            got = c.get("/library_list").json()["items"]
            check("Windows: a reference named in any language is saved, and nothing saved before is lost", s1.get("ok") and s2.get("ok") and [i["name"] for i in got] == ["cmk_1.png", name], str([s1, s2, len(got)]))
            check("After Effects: a saved precomp frame outlives its temporary picture", Path(got[0]["path"]).exists() and c.post("/frame", json={"path": got[0]["path"]}).json().get("ok"))
            c.post("/library_del", json={"id": got[0]["id"]})
            check("removing it removes the kept copy too", not Path(got[0]["path"]).exists() and (d / name).exists() and len(c.get("/library_list").json()["items"]) == 1)
            wt(W._LIB_JSON, '[{"id": "0123456789ab", "path": "/x/caf\u00e9.mp4", "name": "caf\u00e9.mp4"}]', "cp1252")
            check("a list written by an older version is still read", [i["name"] for i in W._lib_load()] == ["caf\u00e9.mp4"])
        finally:
            (W._LIB_DIR, W._LIB_JSON), Path.write_text, Path.read_text = lib, wt, rt
        bad = c.post("/effect_lut", json={"rid": j["rid"], "trims": {"exposure": "NaN", "nonsense": 5}}).json()
        check("a broken slider value is ignored, not baked into the look", bad["ok"] and bad["after"] == j["views"]["after"])
        real, sc.solve = sc.solve, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no vision model here"))
        try:
            with __import__("contextlib").redirect_stderr(__import__("io").StringIO()):
                k = c.post("/match_paths", json={"source_path": str(d / "close.png"), "reference_path": str(d / "wide.png"), "mode": "auto"}).json()
        finally:
            sc.solve = real
        check("if the vision model cannot run there is still a match, and the panel is told", k["ok"] and k["info"]["kind"] == "classic"
              and k["info"]["confidence"] == "low" and "simpler method" in k["info"]["notice"])
    finally:
        W._SLOT_DIR, W._SLOT_COUNTER, W._SLOT_INDEX, W._MATCH_LOG, W._install_lut = saved
        shutil.rmtree(d, ignore_errors=True)


def test_odd_media():
    """Files that are not a plain clip: each of these gave a wrong picture, no
    picture or a stuck engine before 2.0 (second independent review)."""
    print("\n=== 21. Odd media: sound longer than picture, stills, log, dead drives ===")
    import os, subprocess, tempfile, threading, time
    from colourmatik import io as cmio
    ff = cmio._ffmpeg_exe()
    mk = lambda out, *a: subprocess.run([ff, "-y", "-loglevel", "error", *a, str(out)], check=True)
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        # the picture turns from red to blue half way; the sound goes on after it
        mk(d / "long sound.mp4", "-f", "lavfi", "-i", "color=red:s=320x180:r=25:d=2", "-f", "lavfi", "-i", "color=blue:s=320x180:r=25:d=2",
           "-f", "lavfi", "-i", "sine=duration=5", "-filter_complex", "[0][1]concat=n=2:v=1[v]", "-map", "[v]", "-map", "2:a", "-pix_fmt", "yuv420p")
        t0 = time.time(); img = cmio.load_any(d / "long sound.mp4", t=4.8)
        check("past the last picture: the nearest earlier frame, not the first one", img.shape == (180, 320, 3)
              and img[..., 2].mean() > 0.8 and img[..., 0].mean() < 0.2, f"({img.reshape(-1, 3).mean(0).round(2)}, {time.time() - t0:.1f} s)")
        real, seen = cmio.iio.imread, []
        cmio.iio.imread = lambda *a, **k: (seen.append(k), real(*a, **k))[1]
        try:
            cmio.load_image(d / "long sound.mp4")
        finally:
            cmio.iio.imread = real
        check("the image reader never decodes a whole video", seen == [{"index": 0}], f"({seen})")
        mk(d / "still.dpx", "-f", "lavfi", "-i", "color=green:s=320x180", "-frames:v", "1")
        check("a DPX still is read with the playhead anywhere on it", cmio.load_any(d / "still.dpx", t=3.2).shape == (180, 320, 3))
        mk(d / "still.tga", "-f", "lavfi", "-i", "testsrc=s=320x180", "-frames:v", "1")
        check("a single picture asked for as five frames is five whole pictures",
              cmio.load_any(d / "still.tga", frames=5).shape == (900, 320, 3), f"({cmio.load_any(d / 'still.tga', frames=5).shape})")
        mk(d / "Şehir Álbum Москва.mp4", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=1", "-pix_fmt", "yuv420p",
           "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709")
        calls, run = [], cmio.subprocess.run
        cmio.subprocess.run = lambda *a, **k: (calls.append(k), run(*a, **k))[1]
        try:
            info = cmio._probe_video(d / "Şehir Álbum Москва.mp4")
        finally:
            cmio.subprocess.run = run
        check("clip facts are read as UTF-8 whatever the system's code page", bool(calls) and
              all(k.get("encoding") == "utf-8" for k in calls) and info.get("color_space") == "bt709" and info.get("duration") == 1.0, f"({info})")
        n = len(cmio._PROBE_CACHE); cmio._probe_video(d / "not here.mp4")
        check("a file that did not answer is asked again next time", len(cmio._PROBE_CACHE) == n)
        if os.name != "nt":
            from colourmatik import webapp as W
            os.mkfifo(d / "dead drive.mov")
            limit, cmio._READ_TIMEOUT = cmio._READ_TIMEOUT, 2
            cmio._PROBE_CACHE[(str(d / "dead drive.mov"), (d / "dead drive.mov").stat().st_mtime_ns, 0)] = {"duration": 5.0}
            t0 = time.time()
            try:
                cmio.load_any(d / "dead drive.mov", t=1.0); why = "read"
            except ValueError as e:
                why = str(e)
            finally:
                cmio._READ_TIMEOUT = limit
            check("a drive that stopped answering ends in an error that says so", "did not answer" in why and time.time() - t0 < 8, f"({why}, {time.time() - t0:.1f} s)")
            held, real, wait = threading.Event(), cmio.load_any, W._GROUP_WAIT
            cmio.load_any = lambda path, **k: held.wait(20) if "dead" in str(path) else real(path, **k)
            W._GROUP_WAIT, t0 = 2, time.time()
            try:
                g = W.group_shots(W.GroupShotsReq(items=[{"id": 0, "path": str(d / "dead drive.mov")}, {"id": 1, "path": str(d / "still.dpx")}]))
            finally:
                cmio.load_any, W._GROUP_WAIT = real, wait; held.set()
            check("one dead clip does not hold up the whole timeline", isinstance(g, dict) and g["ok"] and g["failed"] == [0]
                  and g["groups"] == [[1]] and time.time() - t0 < 5, f"({g if isinstance(g, dict) else g.body}, {time.time() - t0:.1f} s)")
    plan = lambda **k: cmio._decode_plan({"pix_fmt": "yuv422p10le", "width": 1920, "height": 1080, **k})
    a, trc = plan(color_space="bt2020nc", color_primaries="bt2020")
    check("BT.2020 without an HDR curve is log footage: decoded, never tone-mapped", trc is None and "in_color_matrix=bt2020" in a[1], f"({a}, {trc})")
    check("HLG and PQ are still tone-mapped", plan(color_space="bt2020nc", color_transfer="arib-std-b67")[1] == "arib-std-b67"
          and plan(color_space="bt2020nc", color_transfer="smpte2084")[1] == "smpte2084")


def test_names():
    """Every name the engine uses exists - also on the lines no other test
    reaches, where a typo or a careless deletion would wait for a user."""
    print("\n=== 20. Every name the engine uses exists ===")
    import ast, builtins, symtable
    missing = []
    for f in sorted((Path(__file__).resolve().parents[1] / "colourmatik").glob("*.py")):
        src = f.read_text(encoding="utf-8")
        top = symtable.symtable(src, f.name, "exec")
        have = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
        have |= set(dir(builtins)) | {"__file__", "__name__", "__doc__"} | {n for g in ast.walk(ast.parse(src)) if isinstance(g, ast.Global) for n in g.names}
        todo = [top]
        while todo:
            t = todo.pop()
            todo += t.get_children()
            missing += [f"{f.name}:{t.get_name()}:{s.get_name()}" for s in t.get_symbols()
                        if s.is_referenced() and (s.is_global() or t is top) and s.get_name() not in have]
    check("no undefined name anywhere in the engine", not missing, str(missing))


def test_panels():
    print("\n=== 19. Panels: one source, two hosts ===")
    import re, subprocess
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, str(root / "panel/build.py"), "--check"], capture_output=True, text=True)
    check("built panels, manifests and colourMatik.ccx match panel/ and version.json", r.returncode == 0, r.stdout.strip())
    page, core = (root / "panel/index.html").read_text(encoding="utf-8"), (root / "panel/core.js").read_text(encoding="utf-8")
    ids, used = set(re.findall(r'id="([\w-]+)"', page)), set(re.findall(r'\$\("([\w-]+)"\)', core)) | set(re.findall(r'_(?:on|show)\("([\w-]+)",', core))
    check("every element the logic uses exists on the page", used <= ids, str(sorted(used - ids)))
    css = page[page.index("<style>"):page.index("</style>")]
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    check("no CSS that Premiere's UXP ignores (grid, gap, aspect-ratio, shadows)", not re.search(r"\bgrid\b|\bgap\s*:|aspect-ratio|box-shadow", css))
    text = re.sub(r"<style>.*?</style>|<[^>]+>", " ", page, flags=re.S)
    check("the panel speaks English and asks for no scene type", not re.search(r"[çğışöüÇĞİŞÖÜ]", text + core) and "Same scene" not in page)


if __name__ == "__main__":
    test_accuracy()
    test_distribution()
    test_skin()
    test_lut_correctness()
    test_identity()
    test_decode_plan()
    test_robustness()
    test_slot_retention()
    test_slot_numbers()
    test_frame_cap_and_solver()
    test_update_check()
    test_github_policy()
    test_windows_desktop_user()
    test_windows_update_log()
    test_look_transfer()
    test_mac_engine_autostart()
    test_windows_engine_keeper()
    test_review_and_restart()
    test_bundled_runtime()
    test_face_anchor()
    test_scene_match()
    test_names()
    test_odd_media()
    test_right_frame()
    test_clear_errors()
    test_panels()
    print("\n" + ("=" * 48))
    if FAILS:
        print(f"FAILED: {len(FAILS)} -> {FAILS}")
        sys.exit(1)
    print("ALL TESTS PASSED")
