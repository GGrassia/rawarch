#!/usr/bin/env python3
"""
End-to-end test for rawarch. Needs licmt (../licmt, ../dist/<os>, PATH or RAWARCH_LICMT) and zli, the OpenZL CLI
(../openzl, ../dist/<os>, PATH or RAWARCH_ZLI). A codec whose tool is missing is reported as SKIPPED, and the run fails.

Builds small synthetic DNGs with realistic sensor noise, then:
  - for each codec and mode (lossless, q025, q050, q100): archive -> verify -> restore -> check the restored DNG
    against the source;
  - dithering (format 4): known-answer values of SplitMix64/24-bit generator (scalar and NumPy), byte identity and
    independence from row-block size/threads/codec, |T'-T| <= k/2 in the T domain and saturated pixels exactly white,
    the bias test with and without dithering, refusal of unknown required_features and of unknown dither algorithms;
  - OpenZL payload transform (2x2 and 6x6 phase planes): exact round trip on arbitrary 16-bit data;
  - lossy transform anscombe_c1: knee and continuity (with and without min_step), monotonicity, error within one
    step, exact below a knee whose step is <= 1 DN, saturation;
  - dark (astro-like) scene: added error per level band within the limits, both codecs;
  - X-Trans (6x6) DNG: lossless round trip, noise model, lossy limits, restored CFA pattern; CFA check;
  - thumbnail sidecar (.rawa.jpg) with date and archive reference;
  - CLI: --progress json, --skip-existing, --no-recursive, name clashes, --delete-originals, cancel;
  - output folder = input folder (in place): no original or archive is ever replaced (restore conflicts use
    NAME_d, NAME_d2, ..., NAME_<codec>_<mode>.rawa); non-RAW files are left untouched;
  - TIFF sources (format 3, OpenZL only): 8/16/32/64-bit integer and float, grey and RGB, compressed, tiled,
    planar, big-endian, BigTIFF: identical pixels and tags after restore; EXIF/GPS/Interoperability IFDs, ICC and XMP
    copied byte for byte (little- and big-endian); refusals (alpha, pages, CMYK, palette, Photoshop layers); lossy
    request recorded as fallback; mixed RAW + TIFF folder from the CLI.
Runs in about a minute.
"""
import hashlib, itertools, json, os, shutil, subprocess, sys, tempfile, zipfile
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, ".."))
import rawarch  # noqa: E402

CLI = [sys.executable, os.path.join(here, "..", "rawarch.py")]
results = []
__test__ = False                                         # a script, not a pytest module (test_gui.py imports from it)


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  {detail}" if detail else ""), flush=True)


BAYER = [[0, 1], [1, 2]]
XTRANS = [[1, 1, 0, 1, 1, 2], [1, 1, 2, 1, 1, 0], [2, 0, 1, 0, 2, 1],      # 0 R, 1 G, 2 B (a Fujifilm X-Trans cell)
          [1, 1, 2, 1, 1, 0], [1, 1, 0, 1, 1, 2], [0, 2, 1, 2, 0, 1]]


def synthetic_dng(path_noext, h=512, w=768, gain=0.5, read=9.0, black=512, white=16383, seed=7, pattern=BAYER, dark=False,
                  level=None):
    """dark: most pixels within 10 sigma of black (astro-like), a bright gradient on the right quarter for the noise fit.
    level: a uniform scene at that level (DN above black): no noise model can be fitted on it."""
    from rawarch_vendor.pidng.core import RAW2DNG, DNGTags, Tag
    from rawarch_vendor.pidng.defs import PhotometricInterpretation, CalibrationIlluminant
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    if level is not None:
        scene = np.full((h, w), float(level))
    elif dark:
        scene = 30 * (xx / w) * (0.5 + 0.5 * np.sin(yy / 23.0) ** 2)            # 0..~40 DN above black
        scene[h // 4:h // 2, w // 8:w // 3] = 0                                 # sky background: signal exactly 0
        scene[h // 3:h // 3 + 3, w // 2:w // 2 + 3] = 3000                      # a few stars
        for s, level in enumerate((150, 600, 2500, 9000)):                     # flat bright stripes: noise fit
            scene[s * h // 4:(s + 1) * h // 4, 3 * w // 4:] = level
    else:
        scene = 300 + 9000 * (xx / w) * (0.5 + 0.5 * np.sin(yy / 23.0) ** 2)  # gradients and texture
        scene[100:180, 200:330] = 15500                                         # near-saturated block
        scene[300:420, 500:700] = 40                                            # deep shadow
    n = len(pattern)
    cfa = np.array([0.55, 1.0, 0.7])[np.array(pattern)[yy % n, xx % n]]
    sig = scene * cfa
    noisy = sig + rng.normal(0, 1, sig.shape) * np.sqrt(gain * sig + read ** 2)
    raw = np.clip(np.round(noisy + black), 0, white)
    raw[120:140, 220:240] = white                                               # truly clipped pixels
    raw = raw.astype(np.uint16)
    t = DNGTags()
    t.set(Tag.ImageWidth, w); t.set(Tag.ImageLength, h); t.set(Tag.TileWidth, w); t.set(Tag.TileLength, h)
    t.set(Tag.PhotometricInterpretation, PhotometricInterpretation.Color_Filter_Array)
    t.set(Tag.SamplesPerPixel, 1); t.set(Tag.BitsPerSample, 16)
    t.set(Tag.CFARepeatPatternDim, [n, n]); t.set(Tag.CFAPattern, [c for row in pattern for c in row])
    t.set(Tag.BlackLevel, [black]); t.set(Tag.WhiteLevel, white)
    t.set(Tag.ColorMatrix1, [[8000, 10000], [-2000, 10000], [-800, 10000], [-4000, 10000], [12000, 10000],
                             [2000, 10000], [-500, 10000], [1500, 10000], [6000, 10000]])
    t.set(Tag.CalibrationIlluminant1, CalibrationIlluminant.D65)
    t.set(Tag.AsShotNeutral, [[5, 10], [10, 10], [6, 10]])
    t.set(Tag.Make, "rawarch"); t.set(Tag.Model, "Synthetic"); t.set(Tag.UniqueCameraModel, "rawarch Synthetic")
    t.set(Tag.DateTimeOriginal, "2026:06:14 10:30:00")
    t.set(Tag.BaselineExposure, [[35, 100]])
    w_ = RAW2DNG(); w_.options(t, path="", compress=False); w_.convert(raw, filename=path_noext)
    return path_noext + ".dng", raw


def available(codec):
    try:
        rawarch.codec_info(codec)
        return True
    except rawarch.ToolError as e:
        print(f"SKIPPED {codec}: {e}")
        return False


def cli(*args, stdin_lines=None):
    """Runs the CLI with --progress json; returns (exit code, list of events)."""
    p = subprocess.run(CLI + list(args) + ["--progress", "json"], capture_output=True, text=True,
                       input="".join(l + "\n" for l in stdin_lines or []))
    events = [json.loads(l) for l in p.stdout.splitlines() if l.startswith("{")]
    return p.returncode, events, p.stderr


def raw_visible(path):
    import rawpy
    with rawpy.imread(path) as rp:                      # closed at once: Windows cannot delete open files
        return rp.raw_image_visible.copy()


def test_codecs(td, src, codecs):
    import tifffile
    orig = raw_visible(src)
    for codec in codecs:
        for mode in ("lossless", "q025", "q050", "q100"):
            arcdir, outdir = os.path.join(td, f"arc_{codec}_{mode}"), os.path.join(td, f"dng_{codec}_{mode}")
            out, si, so, dt, err = rawarch.archive_one(src, arcdir, mode, 2, True, codec)
            man = rawarch.verify_one(out, 2, quiet=True)
            dng, _ = rawarch.restore_one(out, outdir, 2)
            back = raw_visible(dng)
            ok = back.shape == orig.shape
            if mode == "lossless":
                ok &= bool(np.array_equal(back, orig))
                ok &= "required_features" not in man and "lossy" not in man
                detail = "pixels identical" if ok else "PIXELS DIFFER"
            else:
                ok &= err is not None and err < rawarch.LOSSY_LIMITS[mode]
                ok &= bool(np.array_equal(back == 16383, orig == 16383))       # clipping preserved exactly
                detail = f"added error {err:.3f} sigma, saturation preserved: {np.array_equal(back == 16383, orig == 16383)}"
            with tifffile.TiffFile(dng) as tf:
                be = tf.pages[0].tags.get("BaselineExposure")
                be = be and be.value
            ok &= be is not None and tuple(be) == (35, 100)                        # DNG tag passthrough
            P = man["payload"]
            ok &= man["format_version"] == 4 and man["raw"]["cfa_repeat"] == [2, 2] and P["layout"] == "bayer2x2"
            ok &= P["shape"] == list(orig.shape)
            if mode != "lossless":
                L = man["lossy"]
                ok &= L["transform"] == "anscombe_c1" and L["min_step"] == 1 and "o" not in L and set(L["error_by_band"]) == set(rawarch.ERROR_BANDS)
                ok &= man.get("required_features") == [rawarch.DITHER_FEATURE]
                D = L.get("dither") or {}
                ok &= D.get("algorithm") == rawarch.DITHER_ALGORITHM and D.get("index") == rawarch.DITHER_INDEX
                ok &= D.get("seed") == rawarch.format_dither_seed(rawarch.dither_seed_from_sha256(man["original"]["sha256"]))
                if mode == "q100":
                    worst = rawarch.worst_band(L["error_by_band"])
                    ok &= worst is not None and worst[1] <= LIMITS["q100"]
            if codec == "licmt":
                ok &= P["codec"] == "licmt" and P["codec_version"] and P["lict_bitstream"] == 1
            else:
                ok &= P["codec"] == "openzl" and P["codec_version"] \
                    and isinstance(P["openzl_format_version"], int) and P["level"] == rawarch.OPENZL_LEVEL
            ok &= not os.path.exists(os.path.join(outdir, "SYNTH_0001.partial.dng"))
            check(f"{codec:6s} {mode:8s} {si/1e6:.2f} -> {so/1e6:.2f} MB", ok, detail)


def test_transform():
    rng = np.random.default_rng(1)
    ok = True
    for shape in ((2, 2), (6, 10), (64, 98)):
        for a in (rng.integers(0, 65536, shape, dtype=np.uint16), np.full(shape, 65535, np.uint16),
                  np.zeros(shape, np.uint16), (np.arange(np.prod(shape)) * 4099 % 65536).astype(np.uint16).reshape(shape)):
            z = rawarch.zl_forward(a)
            ok &= z.dtype == np.uint16 and z.size == a.size
            ok &= bool(np.array_equal(rawarch.zl_inverse(z.reshape(2 * shape[0], shape[1] // 2), shape), a))
    for shape in ((6, 6), (12, 18), (36, 60)):                       # 36 phase planes (X-Trans)
        for a in (rng.integers(0, 65536, shape, dtype=np.uint16), np.full(shape, 65535, np.uint16)):
            z = rawarch.zl_forward(a, 6)
            ok &= bool(np.array_equal(rawarch.zl_inverse(z.reshape(6 * shape[0], shape[1] // 6), shape, 6), a))
    check("openzl transform round trip (random, extremes, wraparound; 2x2 and 6x6)", ok)


# noise models measured on real files (spec): NEF D3S ISO 3200, Sony ARW low ISO, Canon CR3 ISO 4000
NOISE_MODELS = ((0.733, 2.45), (0.357, 1.0), (11.0, 360.0))


def test_lossy_transform():
    ok_c, ok_m, ok_r, ok_s, ok_x, ok_k = True, True, True, True, True, True
    for (g, r), k, m in itertools.product(NOISE_MODELS, (0.25, 0.5), (0, 1)):
        S1, s1 = rawarch.c1_knee(g, r, k, m)
        T1 = (2 / g) * s1
        # the knee is at black without a minimum step or when k*sqrt(r) >= m; otherwise where k*sigma(S1) = m DN
        ok_k &= (S1 == 0.0 and s1 == np.sqrt(r)) if (m == 0 or k * np.sqrt(r) >= m) else \
            bool(S1 > 0 and abs(k * np.sqrt(g * S1 + r) - m) < 1e-9)
        # continuity at the knee: same value, same slope 1/s1 on both sides
        e = 1e-6 * s1
        f = lambda x: rawarch.anscombe_c1(np.array(x), g, r, k, m)
        left, right = (f(S1) - f(S1 - e)) / e, (f(S1 + e) - f(S1)) / e
        ok_c &= abs(f(S1) - T1) <= 1e-12 * T1
        ok_c &= abs(left * s1 - 1) < 1e-5 and abs(right * s1 - 1) < 1e-5
        ok_c &= abs(rawarch.anscombe_c1_inverse(np.array(T1), g, r, k, m) - S1) <= 1e-9 * max(1.0, S1)
        # strictly monotonic, forward and inverse
        S = np.arange(-4000, 20000, 0.25)
        T = rawarch.anscombe_c1(S, g, r, k, m)
        ok_m &= bool(np.all(np.diff(T) > 0)) and bool(np.all(np.diff(rawarch.anscombe_c1_inverse(T, g, r, k, m)) > 0))
        # inverse(forward(S)) within one step k*sigma(S) (+0.5 DN for rounding to integers), saturation exact
        black, white = 600, 16383
        raw = np.arange(0, white + 1, dtype=np.uint16)[None, :]
        idx, p = rawarch.lossy_forward_v2(raw, 0, 0, [[0]], [black], white, g, r, k, m)
        dec = rawarch.lossy_inverse_v2(idx, 0, 0, [[0]], [black], white, p).astype(np.float64)
        S = raw.astype(np.float64) - black
        step = k * np.sqrt(g * np.clip(S, 0, None) + r)
        sat = raw >= white
        ok_r &= p["min_step"] == m and bool(np.all(np.abs(dec - raw)[~sat] <= np.maximum(step, m)[~sat] + 0.5))
        ok_s &= bool(np.all(dec[sat] == white)) and bool(np.all(dec[~sat] < white))
        # below the knee a step of at most 1 DN stores integers exactly
        if k * s1 <= 1:
            ok_x &= bool(np.all(dec[S < S1] == raw[S < S1]))
    check("anscombe_c1: knee where the step reaches min_step", ok_k)
    check("anscombe_c1: value and slope continuous at the knee", ok_c)
    check("anscombe_c1: forward and inverse strictly monotonic", ok_m)
    check("anscombe_c1: inverse(forward(S)) within one step", ok_r)
    check("anscombe_c1: saturated pixels decode to exactly white", ok_s)
    check("anscombe_c1: exact below the knee when its step is <= 1 DN", ok_x)


def test_dither_kat():
    """Known-answer values of the counter-based SplitMix64 generator, scalar and NumPy implementations."""
    kat = ((0, 0, 0xe220a8397b1dcdaf, 0.38331082463264465),
           (0, 1, 0x6e789e6aa1b965f4, -0.0684719979763031),
           (0, 2, 0x06c45d188009454f, -0.4735662043094635),
           (0, 1000, 0x2cfa2f23425329e1, -0.32430747151374817),
           (0x0123456789ABCDEF, 0, 0x157a3807a48faa9d, -0.4161038100719452),
           (0x0123456789ABCDEF, 123456789, 0x18173d3ff6c0ab6c, -0.4058953821659088))
    ok = True
    for seed, i, h, d in kat:
        ds = rawarch.dither_scalar(seed, i)
        da = float(rawarch.dither_array(seed, np.array([i], dtype=np.uint64))[0])
        ok &= rawarch.splitmix64(seed, i) == h and ds == d and da == d
    ii = np.arange(0, 2048, dtype=np.uint64)
    for seed in (0, 0x0123456789ABCDEF, 0xFFFFFFFFFFFFFFFF):
        va = rawarch.dither_array(seed, ii)
        vs = np.array([rawarch.dither_scalar(seed, int(x)) for x in ii])
        ok &= bool(np.array_equal(va, vs)) and bool(np.all((va > -0.5) & (va < 0.5)))
    check("dither generator: known-answer values, scalar == NumPy, values in (-0.5, 0.5)", ok)


def test_dither_bounds():
    """|T' - T| <= k/2 in the T domain for every unsaturated pixel and saturated pixels exactly white."""
    ok_b = ok_s = True
    white, black = 16383, 500
    raw = np.arange(0, white + 1, dtype=np.uint16)[None, :]
    sat = raw >= white
    for (g, r), k in zip(NOISE_MODELS, (0.25, 0.5, 1.0)):
        for seed in (0, 0x0123456789ABCDEF):
            idx, p = rawarch.lossy_forward_v2(raw, 0, 0, [[0]], [black], white, g, r, k, 1, dither_seed=seed)
            q = idx.astype(np.int64) + p["qmin"]
            S = raw.astype(np.float64) - black
            T = rawarch.anscombe_c1(S, g, r, k, 1)
            ii = np.arange(raw.size, dtype=np.uint64).reshape(raw.shape)
            d = rawarch.dither_array(seed, ii)
            Tp = (q.astype(np.float64) - d) * k
            ok_b &= bool(np.all(np.abs(Tp - T)[~sat] <= k / 2)) and bool(np.all(q[sat] == p["qsat"]))
            dec = rawarch.lossy_inverse_v2(idx, 0, 0, [[0]], [black], white, p, raw.shape[1])
            ok_s &= bool(np.all(dec[sat] == white))
    check("dither: |T' - T| <= k/2 for every unsaturated pixel", ok_b)
    check("dither: saturated pixels decode to exactly white, never dithered", ok_s)


def test_dither_bias():
    """Gradient sub-step in T: without dithering the mean error per band is systematically non-zero, with
    subtractive dithering it is within 3*k/sqrt(12)/sqrt(n) in every band."""
    k, seed = 1.0, 0x0123456789ABCDEF
    N, nb = 160000, 16
    T = np.linspace(10.0, 10.8, N)
    idx = np.arange(N, dtype=np.uint64)
    d = rawarch.dither_array(seed, idx)
    Tp_no = np.round(T / k) * k
    Tp_d = (np.round(T / k + d) - d) * k
    bands = np.array_split(np.arange(N), nb)
    m_no = np.array([float(np.mean(Tp_no[b] - T[b])) for b in bands])
    m_d = np.array([float(np.mean(Tp_d[b] - T[b])) for b in bands])
    tol = 3 * (k / np.sqrt(12)) / np.sqrt(len(bands[0]))
    ok = bool(np.max(np.abs(m_no)) > 5 * tol) and bool(np.all(np.abs(m_d) < tol))
    check("dither bias test: without dither systematic bias, with dither |mean| < 3*k/sqrt(12)/sqrt(n) in every band",
          ok, f"max|mean| without {np.max(np.abs(m_no)):.4f}, with {np.max(np.abs(m_d)):.2e}, tol {tol:.4f}")


def test_dither_independence(td, src, codecs):
    """Dither depends only on seed and sensor pixel index: same archive bytes across runs, row-block sizes, jobs,
    and same quantized pixels/lossy manifest across codecs."""
    c = codecs[0]
    out1, *_ = rawarch.archive_one(src, os.path.join(td, "d1"), "q050", 2, True, c)
    out2, *_ = rawarch.archive_one(src, os.path.join(td, "d2"), "q050", 2, True, c)
    out3, *_ = rawarch.archive_one(src, os.path.join(td, "d3"), "q050", 3, True, c)
    ok = open(out1, "rb").read() == open(out2, "rb").read() == open(out3, "rb").read()
    saved = rawarch.CHUNK
    try:
        rawarch.CHUNK = 7
        out4, *_ = rawarch.archive_one(src, os.path.join(td, "d4"), "q050", 2, True, c)
    finally:
        rawarch.CHUNK = saved
    ok &= open(out1, "rb").read() == open(out4, "rb").read()
    m1 = rawarch.read_manifest(out1)
    if len(codecs) > 1:
        outb, *_ = rawarch.archive_one(src, os.path.join(td, "db"), "q050", 2, True, codecs[1])
        mb = rawarch.read_manifest(outb)
        ok &= m1["lossy"] == mb["lossy"] and m1["raw"]["sha256_pixels_payload"] == mb["raw"]["sha256_pixels_payload"]
        ok &= bool(np.array_equal(rawarch.decode_archive(out1, 2)[3], rawarch.decode_archive(outb, 2)[3]))
    outn, *_ = rawarch.archive_one(src, os.path.join(td, "dn"), "q050", 2, True, c, dither=False)
    mn = rawarch.read_manifest(outn)
    ok &= "dither" not in mn["lossy"] and "required_features" not in mn and mn["format_version"] == 4
    check("dither independence: byte-identical archives (runs, CHUNK, jobs) and codec-independent pixels", ok)


def test_dither_manifest_refusals(td, src, codec):
    """Unknown required_features/dither algorithm and inconsistent dither manifests are refused with a clear message."""
    out, *_ = rawarch.archive_one(src, os.path.join(td, "good"), "q050", 2, True, codec)

    def mutate(name, fn):
        dst = os.path.join(td, name)
        with zipfile.ZipFile(out) as zin, zipfile.ZipFile(dst, "w") as zout:
            for n in zin.namelist():
                v = zin.read(n)
                if n == "manifest.json":
                    m = json.loads(v); fn(m); v = json.dumps(m).encode()
                zout.writestr(n, v)
        return dst

    def refused(path, word):
        try:
            rawarch.decode_archive(path, 2)
            return False, "accepted"
        except ValueError as e:
            return word in str(e), str(e)

    ok, msg1 = refused(mutate("unknown_feature.rawa",
                              lambda m: m.__setitem__("required_features", ["dither_splitmix64_u32"])),
                       "non supportate")
    ok &= msg1 and "dither_splitmix64_u32" in msg1
    ok2, msg2 = refused(mutate("unknown_algo.rawa", lambda m: m["lossy"]["dither"].__setitem__("algorithm", "other")),
                        "sconosciuto")
    ok2 &= msg2 and "other" in msg2
    def bad_seed(m):
        m["lossy"]["dither"]["seed"] = "0x0000000000000000" if m["lossy"]["dither"]["seed"] != "0x0000000000000000" else "0x0000000000000001"
    ok3, msg3 = refused(mutate("bad_seed.rawa", bad_seed), "non corrisponde")
    ok4, msg4 = refused(mutate("missing_feature.rawa", lambda m: m.pop("required_features")), "incoerente")
    ok_all = ok and ok2 and ok3 and ok4
    check("dither manifest: unknown required_features/algorithm, wrong seed, missing feature refused",
          ok_all, f"{msg1}; {msg2}; {msg3}; {msg4}")


def band_errors(orig, back, black, g, r):
    """Independent of rawarch: RMS added error in sigma per level band above black, and pixel share."""
    a = orig.astype(np.float64); S = a - black
    e2 = ((back.astype(np.float64) - a) / np.sqrt(g * np.clip(S, 0, None) + r)) ** 2
    out = {}
    for name, lo, hi in (("<=0", -np.inf, 0), ("1-9", 1, 9), ("10-99", 10, 99), ("100-999", 100, 999), ("1000+", 1000, np.inf)):
        m = (S >= lo) & (S <= hi)
        out[name] = (m.mean(), float(np.sqrt(e2[m].mean())) if m.any() else 0.0)
    return out


LIMITS = {"q025": 0.11, "q050": 0.20, "q100": 0.32}


def test_dark_scene(td, codecs):
    """Astro-like scene: most pixels within 10 sigma of black. Every band with >= 0.5 % of the pixels must stay
    within the limit (the 1.0.x offset transform gave up to ~1.3 sigma here)."""
    src, _ = synthetic_dng(os.path.join(td, "DARK_0001"), h=1024, w=1536, dark=True, seed=11)
    orig = raw_visible(src)
    for codec in codecs:
        for mode in ("q025", "q050"):
            out, *_ = rawarch.archive_one(src, os.path.join(td, f"dark_{codec}_{mode}"), mode, 2, True, codec)
            man = rawarch.read_manifest(out)
            dng, _ = rawarch.restore_one(out, os.path.join(td, f"dark_dng_{codec}_{mode}"), 2)
            back = raw_visible(dng)
            L = man["lossy"]
            bands = band_errors(orig, back, 512, L["g"], L["r"])
            dark_share = float(((orig.astype(np.float64) - 512) < 10 * 9).mean())
            ok = dark_share > 0.5
            ok &= all(e <= LIMITS[mode] for share, e in bands.values() if share >= 0.005)
            ok &= all(abs(L["error_by_band"][k]["rms_sigma"] - bands[k][1]) < 1e-3 for k in bands if bands[k][0] > 0)
            ok &= bool(np.array_equal(back == 16383, orig == 16383))
            detail = f"{100 * dark_share:.0f}% within 10 sigma; " + ", ".join(f"{k}: {e:.3f} ({100 * s:.1f}%)" for k, (s, e) in bands.items())
            check(f"dark scene {codec:6s} {mode}", ok, detail)


def test_xtrans(td, codecs):
    """Synthetic X-Trans DNG (sizes not multiples of 6; dark scene, so the noise fit reaches black): lossless round
    trip, noise model, lossy band limits, restored DNG with the same 6x6 pattern."""
    import rawpy, tifffile
    src, _ = synthetic_dng(os.path.join(td, "XT_0001"), h=1024, w=1540, pattern=XTRANS, dark=True, seed=12)
    with rawpy.imread(src) as rp:
        orig, pat0 = rp.raw_image_visible.copy(), rp.raw_pattern.copy()
    for codec in codecs:
        for mode in ("lossless", "q050"):
            out, si, so, dt, err = rawarch.archive_one(src, os.path.join(td, f"xt_{codec}_{mode}"), mode, 2, True, codec)
            man = rawarch.read_manifest(out)
            dng, _ = rawarch.restore_one(out, os.path.join(td, f"xt_dng_{codec}_{mode}"), 2)
            with rawpy.imread(dng) as rp:
                back, pat = rp.raw_image_visible.copy(), rp.raw_pattern.copy()
            with tifffile.TiffFile(dng) as tf:
                tags = tf.pages[0].tags
                dims = tuple(tags["CFARepeatPatternDim"].value); bl = tags["BlackLevelRepeatDim"].value
            P = man["payload"]
            ok = man["raw"]["cfa_repeat"] == [6, 6] and np.array_equal(pat, pat0) and dims == (6, 6) and tuple(bl) == (1, 1)
            ok &= P["layout"] == ("phase6x6" if codec == "openzl" else "bayer2x2")
            if mode == "lossless":
                ok &= bool(np.array_equal(back, orig))
                detail = "pixels identical" if np.array_equal(back, orig) else "PIXELS DIFFER"
            else:
                L = man["lossy"]
                bands = band_errors(orig, back, 512, L["g"], L["r"])
                ok &= all(e <= LIMITS[mode] for share, e in bands.values() if share >= 0.005)
                ok &= abs(L["g"] / 0.5 - 1) < 0.1 and abs(L["r"] / 81 - 1) < 0.1      # true model: g 0.5, r 81
                detail = f"g {L['g']:.3f} r {L['r']:.1f}, worst band {max(e for s, e in bands.values() if s >= 0.005):.3f} sigma"
            check(f"x-trans {codec:6s} {mode:8s} {si/1e6:.2f} -> {so/1e6:.2f} MB", ok, detail)


def test_cfa_rejected(td):
    """Anything but 2x2 / 6x6 RGB is refused with a clear message."""
    ok = True
    for pattern, desc, accepted in (([[0, 1], [3, 2]], b"RGBG", True), (XTRANS, b"RGBG", True),
                                    ([[0, 1, 2], [1, 2, 0], [2, 0, 1]], b"RGBG", False), ([[0, 1], [3, 2]], b"RGBE", False),
                                    ([[1, 1], [1, 1]], b"RGBG", False), (None, b"RGBG", False)):
        try:
            rawarch.check_cfa(pattern, list(desc)); refused = False
        except ValueError as e:
            refused = "non supportato" in str(e)
        ok &= refused != accepted
    check("CFA check: Bayer and X-Trans accepted; 3x3, RGBE, monochrome, none refused", ok)


def test_noise_fit_clipping():
    """The noise fitter ignores blocks with saturated pixels, including a CFA phase that clips below white_level
    (like Nikon D90 green at 3840 with white_level 4095): g stays positive and close to the true gain."""
    rng = np.random.default_rng(31)
    h, w = 768, 1024
    pattern, desc, black, white = BAYER, list(b"RGBG"), [0, 0, 0, 0], 4095
    n = len(pattern)
    yy, xx = np.mgrid[0:h, 0:w]
    scene = np.empty((h, w), dtype=np.float64)
    for k in range(11):                                     # flat bands from 50 to 1050 DN plus a bright clipped band
        y0, y1 = k * 56, (k + 1) * 56
        scene[y0:y1] = 50 + k * 100
    scene[11 * 56:] = 3200
    cfa = np.array([0.55, 1.0, 0.7])[np.array(pattern)[yy % n, xx % n]]
    sig = scene * cfa
    bl = np.array(black)[np.array(pattern)[yy % n, xx % n]]
    raw = np.clip(np.round(sig + rng.normal(0, 1, sig.shape) * np.sqrt(0.5 * sig + 81) + bl), 0, white)
    raw = raw.astype(np.uint16)
    for i in range(n):                                      # the two green phases clip at 1200, below white_level 4095
        for j in range(n):
            if pattern[i][j] == 1:
                raw[i::n, j::n] = np.minimum(raw[i::n, j::n], 1200)
    g, r, diag = rawarch.fit_noise(raw, pattern, desc, black, white)
    ok = 0.30 < g < 0.75 and r > 0 and diag.get("blocchi_saturi_esclusi", 0) > 0
    ok &= [0, 1, 1200] in diag.get("soglie_saturazione", []) and [1, 0, 1200] in diag.get("soglie_saturazione", [])
    check("noise fit ignores saturated phases clipping below white_level", ok,
          f"g {g:.3f} r {r:.1f}, excluded {diag.get('blocchi_saturi_esclusi')}")


def test_fallback(td, src, codec):
    """Cascading fallback: q100 -> q050 -> q025 -> lossless, and lossless when the noise cannot be measured."""
    import rawpy
    with rawpy.imread(src) as rp:
        orig = rp.raw_image.copy()

    def run(path, mode, limits, tag):
        saved, rawarch.LOSSY_LIMITS = rawarch.LOSSY_LIMITS, limits
        warnings = []
        try:
            out, si, so, dt, err = rawarch.archive_one(path, os.path.join(td, "fb-" + tag), mode, 2, True, codec,
                                                       report=lambda ev, **kw: ev == "warning" and warnings.append(kw))
        finally:
            rawarch.LOSSY_LIMITS = saved
        return out, rawarch.read_manifest(out), warnings, err

    out, man, warnings, err = run(src, "q100", {"q025": 0.11, "q050": 0.20, "q100": 0.01}, "q100-q050")
    ok = (man["mode"] == "q050" and man["fallback"]["requested_mode"] == "q100"
          and [x["mode"] for x in man["fallback"]["rejected"]] == ["q100"]
          and len(warnings) == 1 and "q050" in warnings[0]["message"] and "q100" in warnings[0]["message"]
          and "lossy" in man and man["lossy"]["added_error_sigma"] <= 0.20
          and rawarch.archive_settings(man)["mode"] == "q100" and err is not None)
    check("fallback cascade: q100 -> q050", ok, man.get("fallback", {}).get("reason", ""))

    out, man, warnings, err = run(src, "q050", {"q025": 0.11, "q050": 0.01, "q100": 0.32}, "q050-q025")
    ok = (man["mode"] == "q025" and man["fallback"]["requested_mode"] == "q050"
          and [x["mode"] for x in man["fallback"]["rejected"]] == ["q050"]
          and len(warnings) == 1 and "q025" in warnings[0]["message"] and man["lossy"]["added_error_sigma"] <= 0.11)
    check("fallback cascade: q050 -> q025", ok, man.get("fallback", {}).get("reason", ""))

    out, man, warnings, err = run(src, "q100", {"q025": 0.0001, "q050": 0.0001, "q100": 0.0001}, "all")
    _, _, _, back = rawarch.decode_archive(out, 2)
    ok = (man["mode"] == "lossless" and man["fallback"]["requested_mode"] == "q100" and "lossy" not in man
          and "required_features" not in man and err is None and len(warnings) == 1
          and [x["mode"] for x in man["fallback"]["rejected"]] == ["q100", "q050", "q025"]
          and "lossless" in warnings[0]["message"] and np.array_equal(back, orig))
    check("fallback cascade: q100 -> q050 -> q025 -> lossless", ok, man.get("fallback", {}).get("reason", ""))

    flat = synthetic_dng(os.path.join(td, "FLAT"), 128, 192, level=2000)[0]
    out, man, warnings, err = run(flat, "q050", rawarch.LOSSY_LIMITS, "nofit")
    with rawpy.imread(flat) as rp:
        orig_flat = rp.raw_image.copy()
    _, _, _, back = rawarch.decode_archive(out, 2)
    ok = (man["mode"] == "lossless" and man["fallback"]["requested_mode"] == "q050" and "lossy" not in man
          and "required_features" not in man and err is None and len(warnings) == 1
          and "stima del rumore non riuscita" in man["fallback"]["reason"]
          and "rejected" not in man["fallback"] and "lossless" in warnings[0]["message"]
          and np.array_equal(back, orig_flat))
    check("fallback to lossless: noise fit impossible", ok, man.get("fallback", {}).get("reason", ""))


def test_thumbnail(td, src, codec):
    from PIL import Image
    out, *_ = rawarch.archive_one(src, os.path.join(td, "thumbs"), "lossless", 2, True, codec, thumb=True)
    jpg = out + ".jpg"
    ok = os.path.exists(jpg)
    detail = ""
    if ok:
        with Image.open(jpg) as im:
            im.load()
        ex = im.getexif()
        desc = ex.get(0x010E, "")
        dto = ex.get_ifd(0x8769).get(0x9003)
        ok &= im.format == "JPEG" and max(im.size) <= rawarch.THUMB_EDGE
        ok &= os.path.basename(out) in desc and rawarch.read_manifest(out)["original"]["sha256"] in desc
        ok &= dto == "2026:06:14 10:30:00" and ex.get(0x0110) == "Synthetic"
        ok &= abs(os.path.getmtime(jpg) - os.path.getmtime(src)) < 2
        detail = f"{im.size[0]}x{im.size[1]}, DateTimeOriginal {dto}"
    check("thumbnail sidecar", ok, detail)


def test_openzl_parallel(td, src):
    """OpenZL: -j is the number of files compressed at the same time (zli is single-thread per file)."""
    d = os.path.join(td, "par"); os.makedirs(d)
    for n in ("P1", "P2", "P3", "P4"):
        shutil.copy2(src, os.path.join(d, n + ".dng"))
    code, ev, err = cli("archive", d, "-o", os.path.join(td, "par_arc"), "--codec", "openzl",
                        "--mode", "q050", "-j", "4")
    done = [e for e in ev if e["event"] == "done"]
    ok = (code == 0 and len(done) == 4 and len({e["path"] for e in done}) == 4
          and all(os.path.exists(e["out"]) for e in done)
          and len([e for e in ev if e["event"] == "file"]) == 4
          and ev[0]["event"] == "start" and ev[-1]["event"] == "summary")
    check("cli openzl parallel files (-j 4)", ok, err.strip()[-300:] if not ok else "")


def test_cli(td, src, codec):
    base = os.path.join(td, "cli")
    shoot = os.path.join(base, "shoot"); sub = os.path.join(shoot, "day2")
    os.makedirs(sub)
    shutil.copy2(src, os.path.join(shoot, "A.dng")); shutil.copy2(src, os.path.join(sub, "B.dng"))
    arc = os.path.join(base, "arc")

    code, ev, err = cli("archive", shoot, "-o", arc, "--codec", codec, "--keep-tree", "--thumbs", "-j", "2")
    kinds = [e["event"] for e in ev]
    stages = {e["stage"] for e in ev if e["event"] == "stage"}
    ok = code == 0 and kinds[0] == "start" and ev[0]["total"] == 2 and kinds.count("done") == 2 and kinds[-1] == "summary"
    ok &= {"read", "encode", "write", "verify", "thumbnail"} <= stages
    ok &= os.path.exists(os.path.join(arc, "A.rawa.jpg")) and os.path.exists(os.path.join(arc, "day2", "B.rawa"))
    check("cli archive --progress json --keep-tree --thumbs", ok, err.strip()[-300:] if not ok else "")

    code, ev, _ = cli("archive", shoot, "-o", arc, "--codec", codec, "--keep-tree", "--skip-existing")
    kinds = [e["event"] for e in ev]
    check("cli --skip-existing", code == 0 and kinds.count("skip") == 2 and "file" not in kinds)

    with open(os.path.join(shoot, "A.dng"), "ab") as f:
        f.write(b"\0")                                   # same name, different content
    before = sha(os.path.join(arc, "A.rawa"))
    code, ev, err = cli("archive", shoot, "-o", arc, "--codec", codec, "--keep-tree", "--no-recursive")
    variant = os.path.join(arc, f"A_{rawarch.CODEC_TAGS[codec]}_ll.rawa")
    check("cli: a different file with the same name gets the name with the settings, A.rawa untouched",
          code == 0 and ev[0]["total"] == 1 and sha(os.path.join(arc, "A.rawa")) == before and os.path.exists(variant)
          and [e["out"] for e in ev if e["event"] == "done"] == [variant], err.strip()[-300:])
    os.remove(variant)

    shutil.copy2(src, os.path.join(sub, "A.dng"))
    code, ev, _ = cli("archive", shoot, "-o", os.path.join(base, "flat2"), "--codec", codec)
    check("cli refuses name clashes without --keep-tree", code == 2 and ev[0]["event"] == "fatal"
          and not os.path.exists(os.path.join(base, "flat2")))

    code, ev, _ = cli("restore", arc, "-o", os.path.join(base, "dng"), "--keep-tree")
    ok = code == 0 and os.path.exists(os.path.join(base, "dng", "A.dng")) and os.path.exists(os.path.join(base, "dng", "day2", "B.dng"))
    check("cli restore --keep-tree", ok)

    code, ev, _ = cli("verify", arc)
    check("cli verify", code == 0 and [e["event"] for e in ev].count("done") == 2)

    # --delete-originals: permanent delete only after a verified archive
    victim = os.path.join(base, "victim"); os.makedirs(victim)
    vfile = os.path.join(victim, "V.dng")
    shutil.copy2(src, vfile)
    args = rawarch.argparse.Namespace(inputs=[victim], out=os.path.join(base, "varc"), mode="lossless", codec=codec,
                                      no_verify=False, thumbs=False, delete_originals=True, keep_tree=False,
                                      skip_existing=False, no_recursive=False, jobs=2)
    code = rawarch.cmd_archive(args, rawarch.Reporter(False))
    check("--delete-originals permanently deletes only after a verified archive",
          code == 0 and not os.path.exists(vfile) and os.path.exists(os.path.join(base, "varc", "V.rawa")))
    shutil.copy2(src, vfile)
    p = subprocess.run(CLI + ["archive", victim, "-o", base, "--delete-originals", "--no-verify"], capture_output=True, text=True)
    check("--delete-originals refused with --no-verify", p.returncode == 2 and os.path.exists(vfile))


def test_cancel(td, src):
    """Cancel while licmt is running: exit code 3, 'cancelled' event, no .partial left behind."""
    d = os.path.join(td, "cancel"); os.makedirs(d)
    big, _ = synthetic_dng(os.path.join(d, "BIG"), h=2048, w=3072)
    arc = os.path.join(d, "arc")
    p = subprocess.Popen(CLI + ["archive", big, "-o", arc, "--codec", "licmt", "-j", "1", "--progress", "json"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    events = []
    for line in p.stdout:
        e = json.loads(line); events.append(e)
        if e.get("stage") == "encode":
            p.stdin.write("cancel\n"); p.stdin.flush()
    p.wait(timeout=120)
    left = os.listdir(arc) if os.path.isdir(arc) else []
    check("cancel during encoding", p.returncode == 3 and events[-1]["event"] == "cancelled" and not left,
          f"exit {p.returncode}, left {left}")


def tiff_with_exif(path, bo, h=90, w=140):
    """uint16 RGB TIFF written by hand (independent of rawarch.write_tiff), with Orientation 6, an ICC profile, XMP and
    EXIF (with an Interoperability IFD) and GPS IFDs. Returns the pixels."""
    import struct
    rng = np.random.default_rng(21)
    img = rng.integers(0, 65536, (h, w, 3), dtype=np.uint16)
    data = img.astype(np.dtype("u2").newbyteorder(bo)).tobytes()
    P = lambda fmt, *v: struct.pack(bo + fmt, *v)
    out = bytearray((b"II" if bo == "<" else b"MM") + P("HI", 42, 0))
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1}

    def ifd(entries):                                     # entries: (code, type, count, value bytes)
        if len(out) % 2:
            out.append(0)
        off = len(out)
        pos = off + 2 + 12 * len(entries) + 4
        body, extra = b"", b""
        for code, typ, count, val in sorted(entries):
            assert len(val) == sizes[typ] * count
            if len(val) <= 4:
                field = val.ljust(4, b"\0")
            else:
                extra += b"\0" * ((pos + len(extra)) % 2)
                field = P("I", pos + len(extra)); extra += val
            body += P("HHI", code, typ, count) + field
        out.extend(P("H", len(entries)) + body + P("I", 0) + extra)
        return off

    asc = lambda s: (2, len(s) + 1, s.encode() + b"\0")
    interop = ifd([(1, *asc("R98"))])
    exif = ifd([(36867, *asc("2021:07:08 09:10:11")), (33434, 5, 1, P("II", 1, 250)), (34855, 3, 1, P("H", 400)),
                (40965, 4, 1, P("I", interop))])
    gps = ifd([(1, *asc("N")), (2, 5, 3, P("6I", 45, 1, 30, 1, 1250, 100))])
    strip = len(out); out.extend(data)
    icc, xmp = bytes(range(256)) * 2, '<x:xmpmeta xmlns:x="adobe:ns:meta/">città</x:xmpmeta>'.encode()
    ifd0 = ifd([(256, 4, 1, P("I", w)), (257, 4, 1, P("I", h)), (258, 3, 3, P("3H", 16, 16, 16)), (259, 3, 1, P("H", 1)),
                (262, 3, 1, P("H", 2)), (271, *asc("Nikon")), (272, *asc("Coolscan 5000")), (273, 4, 1, P("I", strip)),
                (274, 3, 1, P("H", 6)), (277, 3, 1, P("H", 3)), (278, 4, 1, P("I", h)), (279, 4, 1, P("I", len(data))),
                (284, 3, 1, P("H", 1)), (305, *asc("scanner")), (700, 1, len(xmp), xmp), (34675, 7, len(icc), icc),
                (34665, 4, 1, P("I", exif)), (34853, 4, 1, P("I", gps))])
    out[4:8] = P("I", ifd0)
    with open(path, "wb") as f:
        f.write(out)
    return img


def tiff_tags(path):
    """Every tag of the first page except the file structure, as comparable values (tifffile, not rawarch). tifffile
    gives the Interoperability IFD inside EXIF as its file offset, which changes on rewrite: left out (Pillow checks it)."""
    import tifffile
    norm = lambda v: v.tolist() if isinstance(v, np.ndarray) else \
        {k: norm(x) for k, x in v.items() if k != "InteroperabilityTag"} if isinstance(v, dict) else v
    with tifffile.TiffFile(path) as tf:
        return {t.name: norm(t.value) for t in tf.pages[0].tags if t.code not in rawarch.TIFF_STRUCT_CODES}, tf.byteorder


def test_tiff_transform():
    """planes_forward / planes_inverse: bit-exact for every sample width, including float specials."""
    rng = np.random.default_rng(3)
    ok = True
    specials = np.array([0.0, -0.0, np.inf, -np.inf, np.nan, 5e-324, -5e-324, 1e308, -1e308, 1.0, -1.0])
    for dt in ("u1", "u2", "i2", "u4", "i4", "f2", "f4", "f8", "u8"):
        dt = np.dtype(dt)
        for shape in ((1, 1, 1), (7, 5, 3), (64, 33, 1)):
            if dt.kind == "f":
                with np.errstate(over="ignore"):                         # 1e308 -> inf in float16/32: wanted
                    a = np.concatenate([specials.astype(dt), rng.normal(0, 1e3, np.prod(shape)).astype(dt)])[:np.prod(shape)]
                bits = rng.integers(0, 256, np.prod(shape) * dt.itemsize, dtype=np.uint8).view(dt)  # any bit pattern, NaN payloads too
                cands = (a.reshape(shape), bits.reshape(shape))
            else:
                info = np.iinfo(dt)
                cands = (rng.integers(info.min, info.max, shape, dtype=dt, endpoint=True), np.full(shape, info.max, dt),
                         np.full(shape, info.min, dt))
            for a in cands:
                z = rawarch.planes_forward(a)
                back = rawarch.planes_inverse(z, a.shape, dt)
                ok &= z.dtype == np.dtype(f"u{dt.itemsize}") and back.dtype == dt and back.tobytes() == a.tobytes()
    check("TIFF transform round trip (8-64 bit, signed, float specials and NaN payloads)", ok)


def test_tiff(td):
    import tifffile
    from PIL import Image
    d = os.path.join(td, "tiff"); os.makedirs(d)
    rng = np.random.default_rng(9)
    yy, xx = np.mgrid[0:301, 0:457]
    smooth = (0.2 + 0.6 * (xx / 457) * (0.5 + 0.5 * np.sin(yy / 17.0) ** 2))[..., None] * [0.9, 1.0, 0.7]
    photo = np.clip(smooth + rng.normal(0, 0.004, smooth.shape), 0, 1)
    sky = 0.02 + 0.01 * xx / 457 + rng.normal(0, 0.0015, xx.shape)
    sky[150:153, 200:203] = 0.8
    cases = {
        "u8_gray.tif": dict(data=(photo[..., 1] * 255).round().astype(np.uint8)),
        "u16_rgb_lzw.tif": dict(data=(photo * 65535).round().astype(np.uint16), compression="lzw", predictor=2),
        "u16_rgb_be.tiff": dict(data=(photo * 65535).round().astype(np.uint16), byteorder=">"),
        "f32_rgb_planar.tif": dict(data=(smooth * sky[..., None]).astype(np.float32).transpose(2, 0, 1),
                                   planarconfig="separate", photometric="rgb"),
        "f32_gray_nan.tif": dict(data=np.where(sky > 0.5, np.nan, sky - 0.025).astype(np.float32)),
        "f64_gray_be.tif": dict(data=sky, byteorder=">"),
        "i16_gray.tif": dict(data=((sky - 0.02) * 30000).astype(np.int16)),
        "u32_gray_zlib.tif": dict(data=(sky * 4e9).astype(np.uint32), compression="zlib"),
        "u16_bigtiff.tif": dict(data=(photo * 65535).astype(np.uint16), bigtiff=True),
        "u8_rgb_tiled_jpeg.tif": dict(data=(photo * 255).astype(np.uint8), tile=(64, 64), compression="jpeg"),
        "u16_minwhite.tif": dict(data=(photo[..., 0] * 65535).astype(np.uint16), photometric="miniswhite"),
    }
    for name, kw in cases.items():
        data = kw.pop("data")
        tifffile.imwrite(os.path.join(d, name), data, metadata=None, software="rawarch test", resolution=(300, 300),
                         description="test", **kw)
    exif_src = {"exif_le.tif": tiff_with_exif(os.path.join(d, "exif_le.tif"), "<"),
                "exif_be.tif": tiff_with_exif(os.path.join(d, "exif_be.tif"), ">")}
    arc, res = os.path.join(d, "arc"), os.path.join(d, "res")
    for name in list(cases) + list(exif_src):
        src = os.path.join(d, name)
        warnings = []
        out, si, so, dt, err = rawarch.archive_one(src, arc, "lossless", 2, True, "openzl", thumb=True,
                                                   report=lambda ev, **kw: ev == "warning" and warnings.append(kw))
        man = rawarch.verify_one(out, 2, quiet=True)
        back, _ = rawarch.restore_one(out, res, 2)
        with tifffile.TiffFile(src) as t1, tifffile.TiffFile(back) as t2:
            a, b = t1.pages[0].asarray(), t2.pages[0].asarray()
            ph1 = int(t1.pages[0].photometric)
            same_ph = (2 if ph1 == 6 else ph1) == int(t2.pages[0].photometric)   # JPEG YCbCr: decoded, restored RGB
        (g1, bo1), (g2, bo2) = tiff_tags(src), tiff_tags(back)
        a = a.transpose(1, 2, 0) if a.ndim == 3 and a.shape[0] == 3 and t1.pages[0].planarconfig == 2 else a
        ok = a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes() and same_ph
        ok &= repr(g1) == repr(g2) and bo1 == bo2 and not warnings and err is None
        ok &= man["format_version"] == 3 and man["source"] == "tiff" and man["mode"] == "lossless"
        ok &= man["payload"]["codec"] == "openzl" and man["payload"]["layout"] == "planes"
        ok &= os.path.basename(back) == name and abs(os.path.getmtime(back) - os.path.getmtime(src)) < 2
        ok &= os.path.exists(out + ".jpg") and not [f for f in os.listdir(res) if ".partial" in f]
        if name in exif_src:
            ok &= np.array_equal(b, exif_src[name])
            ok &= g2.get("ExifTag", {}).get("DateTimeOriginal") == "2021:07:08 09:10:11" and g2["ExifTag"].get("ISOSpeedRatings") == 400
            with Image.open(back) as im:                                 # Pillow: also follows the Interop IFD
                ex = im.getexif().get_ifd(0x8769)
                ok &= ex.get(0x9003) == "2021:07:08 09:10:11" and im.getexif().get_ifd(0xA005).get(1) == "R98"
            ok &= g2.get("GPSTag", {}).get("GPSLatitudeRef") == "N" and g2.get("Orientation") == 6
            ok &= g2.get("InterColorProfile") == bytes(range(256)) * 2 and "città".encode() in bytes(g2.get("XMP", b""))
            with Image.open(out + ".jpg") as im:
                ok &= im.size[1] > im.size[0]                            # Orientation 6: thumbnail rotated
            ok &= man["core_exif"].get("Make") == "Nikon" and man["core_exif"].get("DateTimeOriginal") == "2021:07:08 09:10:11"
        detail = f"{a.dtype}{'' if a.ndim == 2 else ' x' + str(a.shape[-1])}, tags {len(g2)}, {bo2}"
        check(f"tiff {name:22s} {si/1e3:6.0f} -> {so/1e3:6.0f} kB", ok, detail)

    # dark linear data: the thumbnail is stretched, not black
    with Image.open(os.path.join(arc, "f32_rgb_planar.rawa.jpg")) as im:
        med = float(np.median(np.asarray(im.convert("L"))))
    check("tiff thumbnail of dark linear data stretched", 30 < med < 120, f"median {med:.0f}/255")

    # refused, with a clear message
    bad = {"alpha.tif": (dict(photometric="rgb", extrasamples=[2]), np.zeros((20, 30, 4), np.uint8), "canali extra"),
           "pages.tif": (dict(photometric="rgb"), np.zeros((2, 20, 30, 3), np.uint8), "pagine"),
           "cmyk.tif": (dict(photometric="separated"), np.zeros((20, 30, 4), np.uint8), "CMYK"),
           "palette.tif": (dict(photometric="palette", colormap=np.zeros((3, 256), np.uint16)), np.zeros((20, 30), np.uint8), "Palette"),
           "layers.tif": (dict(photometric="rgb", extratags=[(37724, 7, 64, b"Adobe Photoshop Document Data Block\0".ljust(64, b"\0"), True)]),
                          np.zeros((20, 30, 3), np.uint8), "livelli"),
           "layers_short.tif": (dict(photometric="rgb", extratags=[(37724, 7, 4, b"8BPS", True)]),   # tifffile drops it
                                np.zeros((20, 30, 3), np.uint8), "livelli")}
    ok, msgs = True, []
    for name, (kw, data, word) in bad.items():
        tifffile.imwrite(os.path.join(d, name), data, **kw)
        try:
            rawarch.archive_one(os.path.join(d, name), os.path.join(d, "bad"), "lossless", 2)
            ok = False; msgs.append(f"{name} accepted")
        except ValueError as e:
            ok &= word in str(e); msgs.append(str(e))
    ok &= not os.path.exists(os.path.join(d, "bad")) or not os.listdir(os.path.join(d, "bad"))
    check("tiff refused: alpha, pages, CMYK, palette, Photoshop layers", ok, "" if ok else "; ".join(msgs))

    # lossy and licmt requests: TIFF archived lossless with OpenZL, recorded and reported
    warnings = []
    out, *_ = rawarch.archive_one(os.path.join(d, "u8_gray.tif"), os.path.join(d, "fb"), "q050", 2, True, "licmt",
                                  report=lambda ev, **kw: ev == "warning" and warnings.append(kw["message"]))
    man = rawarch.read_manifest(out)
    check("tiff: q050 and licmt requested -> lossless with openzl, fallback recorded",
          man["mode"] == "lossless" and man["fallback"]["requested_mode"] == "q050" and man["payload"]["codec"] == "openzl"
          and len(warnings) == 2, "; ".join(warnings))

    # an archive of a format newer than this rawarch is refused
    import zipfile
    newer = os.path.join(d, "newer.rawa")
    with zipfile.ZipFile(out) as zin, zipfile.ZipFile(newer, "w") as zout:
        for n in zin.namelist():
            v = zin.read(n)
            if n == "manifest.json":
                v = json.dumps(dict(json.loads(v), format_version=rawarch.FORMAT_VERSION + 1)).encode()
            zout.writestr(n, v)
    try:
        rawarch.verify_one(newer, 2, quiet=True); refused = False
    except ValueError as e:
        refused = "versione piu' recente" in str(e)
    check("archive of a newer format refused", refused)


def test_cli_mixed(td, src):
    """One folder with a RAW and a TIFF, --mode q050: the RAW lossy (format 4), the TIFF lossless (format 3)."""
    import tifffile
    d = os.path.join(td, "mixed"); os.makedirs(d)
    shutil.copy2(src, os.path.join(d, "A.dng"))
    tifffile.imwrite(os.path.join(d, "B.tif"), np.arange(120 * 80, dtype=np.uint16).reshape(120, 80))
    code, ev, err = cli("archive", d, "-o", os.path.join(td, "mixed_arc"), "--mode", "q050")
    done = {os.path.basename(e["path"]): e for e in ev if e["event"] == "done"}
    ok = code == 0 and set(done) == {"A.dng", "B.tif"}
    ok &= ok and done["A.dng"]["mode"] == "q050" and done["B.tif"]["mode"] == "lossless" and done["B.tif"]["fallback"]["requested_mode"] == "q050"
    ma, mb = (rawarch.read_manifest(os.path.join(td, "mixed_arc", n)) for n in ("A.rawa", "B.rawa")) if ok else ({}, {})
    ok &= ma.get("format_version") == 4 and mb.get("format_version") == 3
    code, ev, _ = cli("restore", os.path.join(td, "mixed_arc"), "-o", os.path.join(td, "mixed_res"))
    ok &= code == 0 and sorted(os.listdir(os.path.join(td, "mixed_res"))) == ["A.dng", "B.tif"]
    check("cli: RAW + TIFF in one folder with --mode q050", ok, err.strip()[-300:] if not ok else "")


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def test_same_folder(td, src, codec):
    """Output folder = input folder. archive: same original and same settings (format version included) is skipped,
    other settings go to NAME_<codec>_<mode>.rawa and no archive is replaced. restore: an existing file (the original)
    is never replaced, the DNG/TIFF is written as NAME_d, then NAME_d2, ..."""
    import tifffile
    d = os.path.join(td, "same"); os.makedirs(d)
    shutil.copy2(src, os.path.join(d, "shot.dng"))
    tifffile.imwrite(os.path.join(d, "scan.tif"), np.arange(120 * 160 * 3, dtype=np.uint16).reshape(120, 160, 3),
                     compression="zlib")
    c = rawarch.CODEC_TAGS[codec]
    snap = lambda: {n: sha(os.path.join(d, n)) for n in sorted(os.listdir(d))}
    def run(*a):
        code, ev, err = cli(*a)
        return code, {os.path.basename(e["path"]): e for e in ev if e["event"] in ("done", "skip", "error")}, err

    orig = snap()
    code, r, err = run("archive", d, "-o", d, "--codec", codec)
    check("same folder: archive", code == 0 and sorted(os.listdir(d)) == ["scan.rawa", "scan.tif", "shot.dng", "shot.rawa"],
          err.strip()[-300:])
    first = snap()

    code, r, _ = run("archive", d, "-o", d, "--codec", codec)
    check("same folder: same settings skipped (without --skip-existing)",
          code == 0 and {e["event"] for e in r.values()} == {"skip"} and snap() == first)

    code, r, err = run("archive", d, "-o", d, "--codec", codec, "--mode", "q050")
    ok = code == 0 and r["shot.dng"]["event"] == "done" and r["shot.dng"]["out"] == os.path.join(d, f"shot_{c}_q050.rawa")
    ok &= r["scan.tif"]["event"] == "skip"                 # a TIFF is always lossless: same settings
    ok &= all(snap()[n] == first[n] for n in first)
    check("same folder: other mode -> shot_<codec>_q050.rawa, shot.rawa untouched", ok, err.strip()[-300:])

    code, r, _ = run("archive", d, "-o", d, "--codec", codec, "--mode", "q050", "--no-dither")
    check("same folder: --no-dither -> shot_<codec>_q050_nodither.rawa",
          code == 0 and r["shot.dng"].get("out") == os.path.join(d, f"shot_{c}_q050_nodither.rawa"))
    code, r, _ = run("archive", d, "-o", d, "--codec", codec, "--mode", "q050")
    check("same folder: the settings-named archive is skipped too", code == 0 and r["shot.dng"]["event"] == "skip")

    # an older archive with otherwise identical settings is not "the same": the format version counts
    m = rawarch.read_manifest(os.path.join(d, "shot.rawa"))
    have = rawarch.archive_settings(dict(m, format_version=m["format_version"] - 1))
    check("same folder: a different format version is not the same settings",
          not rawarch.same_settings(have, rawarch.requested_settings(os.path.join(d, "shot.dng"), "lossless", codec, True)))

    archived = snap()
    code, r, err = run("restore", d, "-o", d)
    after = snap()
    ok = code == 0 and all(after[n] == orig[n] for n in orig)
    ok &= {"shot_d.dng", "scan_d.tif", f"shot_{c}_q050.dng", f"shot_{c}_q050_nodither.dng"} <= set(after)
    ok &= np.array_equal(tifffile.imread(os.path.join(d, "scan_d.tif")), tifffile.imread(os.path.join(d, "scan.tif")))
    check("same folder: restore never replaces the originals (conflict -> _d)", ok, err.strip()[-300:])

    code, r, _ = run("restore", d, "-o", d, "--skip-existing")
    check("same folder: restore --skip-existing skips what is already restored",
          code == 0 and {e["event"] for e in r.values()} == {"skip"} and snap() == after)
    code, r, err = run("restore", d, "-o", d)             # NAME and NAME_d exist: next free NAME_d2, no overwrite
    now = snap()
    ok = (code == 0 and {"shot_d2.dng", "scan_d2.tif", f"shot_{c}_q050_d.dng",
                         f"shot_{c}_q050_nodither_d.dng"} <= set(now)
          and all(now[n] == after[n] for n in after) and all(after[n] == archived[n] for n in archived)
          and not any(".partial" in n for n in now))
    check("same folder: restore again uses _d2/_d and never replaces anything", ok, err.strip()[-300:])


def test_in_place(td, src, codec):
    """In-place on a local mixed folder: archives next to originals, non-RAW files untouched, subfolders kept,
    restore conflicts use _d/_d2, --skip-existing recognises previous _d restores."""
    d = os.path.join(td, "inplace", "shoot")
    os.makedirs(os.path.join(d, "day2"))
    shutil.copy2(src, os.path.join(d, "A.dng"))
    shutil.copy2(src, os.path.join(d, "day2", "B.dng"))
    extras = {"photo.jpg": b"\xff\xd8\xff\xe0fakejpg", "notes.txt": b"hello\n", ".DS_Store": b"\0\1\2"}
    for n, b in extras.items():
        with open(os.path.join(d, n), "wb") as f:
            f.write(b)
    with open(os.path.join(d, "day2", "sidecar.xmp"), "wb") as f:
        f.write(b"<xmp/>")
    snap = lambda root: {os.path.relpath(os.path.join(r, n), root).replace(os.sep, "/"): sha(os.path.join(r, n))
                         for r, _, fs in os.walk(root) for n in fs}
    before = snap(d)
    args = ["archive", d, "-o", d, "--codec", codec, "--mode", "q050", "--keep-tree", "--skip-existing"]
    code, ev, err = cli(*args)
    done = [e["out"] for e in ev if e["event"] == "done"]
    after_arch = snap(d)
    ok = (code == 0 and {os.path.basename(p) for p in done} == {"A.rawa", "B.rawa"}
          and os.path.exists(os.path.join(d, "A.rawa")) and os.path.exists(os.path.join(d, "day2", "B.rawa"))
          and {k for k in after_arch if k not in before} == {"A.rawa", "day2/B.rawa"}
          and all(after_arch[k] == v for k, v in before.items()))
    check("in place: archives next to originals, subfolders kept, non-RAW untouched", ok, err.strip()[-300:])

    code, ev, _ = cli(*args)
    kinds = [e["event"] for e in ev]
    check("in place: rerun with same settings skips both archives",
          code == 0 and kinds.count("skip") == 2 and "file" not in kinds and snap(d) == after_arch)

    code, ev, err = cli("restore", d, "-o", d, "--keep-tree", "--skip-existing")
    after_res = snap(d)
    ok = (code == 0 and {k for k in after_res if k not in after_arch} == {"A_d.dng", "day2/B_d.dng"}
          and all(after_res[k] == v for k, v in after_arch.items()))
    check("in place: restore writes DNG next to originals with _d suffix, originals untouched", ok, err.strip()[-300:])

    code, ev, _ = cli("restore", d, "-o", d, "--keep-tree", "--skip-existing")
    kinds = [e["event"] for e in ev]
    check("in place: restore --skip-existing recognises previous _d restores",
          code == 0 and kinds.count("skip") == 2 and snap(d) == after_res)

    code, ev, err = cli("restore", d, "-o", d, "--keep-tree")
    after2 = snap(d)
    ok = (code == 0 and {k for k in after2 if k not in after_res} == {"A_d2.dng", "day2/B_d2.dng"}
          and all(after2[k] == v for k, v in after_res.items()) and not any(".partial" in n for n in after2))
    check("in place: second restore without skip uses _d2, nothing replaced", ok, err.strip()[-300:])

    only = os.path.join(td, "inplace", "only_nonraw")
    os.makedirs(only)
    for n, b in extras.items():
        with open(os.path.join(only, n), "wb") as f:
            f.write(b)
    before_only = snap(only)
    code, ev, _ = cli("archive", only, "-o", only, "--codec", codec, "--keep-tree")
    check("in place: a folder with only non-RAW files does nothing",
          code == 0 and not [e for e in ev if e["event"] in ("file", "done", "error")] and snap(only) == before_only)


def main():
    sys.stdout.reconfigure(errors="replace")              # messages with σ on a non-UTF-8 console
    codecs = [c for c in rawarch.CODECS if available(c)]
    with tempfile.TemporaryDirectory() as td:
        src, _ = synthetic_dng(os.path.join(td, "SYNTH_0001"))
        test_transform()
        test_tiff_transform()
        test_lossy_transform()
        test_dither_kat()
        test_dither_bounds()
        test_dither_bias()
        test_noise_fit_clipping()
        test_cfa_rejected(td)
        test_codecs(td, src, codecs)
        if codecs:
            test_dither_independence(td, src, codecs)
            test_dither_manifest_refusals(td, src, codecs[0])
        if "openzl" in codecs:
            test_openzl_parallel(td, src)
        test_dark_scene(td, codecs)
        test_xtrans(td, codecs)
        if codecs:
            test_fallback(td, src, codecs[0])
            test_thumbnail(td, src, codecs[-1])
            test_cli(td, src, codecs[-1])
        if "openzl" in codecs:                              # the TIFF in the folder needs zli
            test_same_folder(td, src, codecs[-1])
        if codecs:
            test_in_place(td, src, codecs[0])
        if "openzl" in codecs:
            test_tiff(td)
            test_cli_mixed(td, src)
        if "licmt" in codecs:
            test_cancel(td, src)
    fails = results.count(False) + (len(rawarch.CODECS) - len(codecs))
    print("all end-to-end tests passed" if not fails else f"{fails} test(s) FAILED or SKIPPED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
