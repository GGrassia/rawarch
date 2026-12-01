#!/usr/bin/env python3
"""
End-to-end test for rawarch. Needs licmt (../licmt, ../dist/<os>, PATH or RAWARCH_LICMT) and zli, the OpenZL CLI
(../openzl, ../dist/<os>, PATH or RAWARCH_ZLI). A codec whose tool is missing is reported as SKIPPED, and the run fails.

Builds small synthetic DNGs with realistic sensor noise, then:
  - for each codec and mode: archive -> verify -> restore -> check the restored DNG against the source;
  - OpenZL payload transform (2x2 and 6x6 phase planes): exact round trip on arbitrary 16-bit data;
  - lossy transform anscombe_c1: knee and continuity (with and without min_step), monotonicity, error within one
    step, exact below a knee whose step is <= 1 DN, saturation;
  - dark (astro-like) scene: added error per level band within the limits, both codecs;
  - X-Trans (6x6) DNG: lossless round trip, noise model, lossy limits, restored CFA pattern; CFA check;
  - thumbnail sidecar (.rawa.jpg) with date and archive reference;
  - CLI: --progress json, --skip-existing, --no-recursive, name clashes, --delete-originals, cancel.
Runs in about a minute.
"""
import itertools, json, os, shutil, subprocess, sys, tempfile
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
        for mode in ("lossless", "q025", "q050"):
            arcdir, outdir = os.path.join(td, f"arc_{codec}_{mode}"), os.path.join(td, f"dng_{codec}_{mode}")
            out, si, so, dt, err = rawarch.archive_one(src, arcdir, mode, 2, True, codec)
            man = rawarch.verify_one(out, 2, quiet=True)
            dng, _ = rawarch.restore_one(out, outdir, 2)
            back = raw_visible(dng)
            ok = back.shape == orig.shape
            if mode == "lossless":
                ok &= bool(np.array_equal(back, orig))
                detail = "pixels identical" if ok else "PIXELS DIFFER"
            else:
                ok &= err is not None and err < (0.13 if mode == "q025" else 0.25)
                ok &= bool(np.array_equal(back == 16383, orig == 16383))       # clipping preserved exactly
                detail = f"added error {err:.3f} sigma, saturation preserved: {np.array_equal(back == 16383, orig == 16383)}"
            with tifffile.TiffFile(dng) as tf:
                be = tf.pages[0].tags.get("BaselineExposure")
                be = be and be.value
            ok &= be is not None and tuple(be) == (35, 100)                        # DNG tag passthrough
            P = man["payload"]
            ok &= man["format_version"] == 2 and man["raw"]["cfa_repeat"] == [2, 2] and P["layout"] == "bayer2x2"
            ok &= P["shape"] == list(orig.shape)
            if mode != "lossless":
                L = man["lossy"]
                ok &= L["transform"] == "anscombe_c1" and L["min_step"] == 1 and "o" not in L and set(L["error_by_band"]) == set(rawarch.ERROR_BANDS)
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


def band_errors(orig, back, black, g, r):
    """Independent of rawarch: RMS added error in sigma per level band above black, and pixel share."""
    a = orig.astype(np.float64); S = a - black
    e2 = ((back.astype(np.float64) - a) / np.sqrt(g * np.clip(S, 0, None) + r)) ** 2
    out = {}
    for name, lo, hi in (("<=0", -np.inf, 0), ("1-9", 1, 9), ("10-99", 10, 99), ("100-999", 100, 999), ("1000+", 1000, np.inf)):
        m = (S >= lo) & (S <= hi)
        out[name] = (m.mean(), float(np.sqrt(e2[m].mean())) if m.any() else 0.0)
    return out


LIMITS = {"q025": 0.11, "q050": 0.20}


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


def test_fallback(td, src, codec):
    """A lossy archive outside the limits, or whose noise cannot be measured, is written lossless and says so."""
    import rawpy
    for why, path, limits in (("error over the limit", src, {"q025": 0.11, "q050": 0.01}),
                              ("noise fit impossible", synthetic_dng(os.path.join(td, "FLAT"), 128, 192, level=2000)[0],
                               rawarch.LOSSY_LIMITS)):
        saved, rawarch.LOSSY_LIMITS = rawarch.LOSSY_LIMITS, limits
        warnings = []
        try:
            out, si, so, dt, err = rawarch.archive_one(path, os.path.join(td, "fallback"), "q050", 2, True, codec,
                                                       report=lambda ev, **kw: ev == "warning" and warnings.append(kw))
        finally:
            rawarch.LOSSY_LIMITS = saved
        man = rawarch.read_manifest(out)
        _, _, _, back = rawarch.decode_archive(out, 2)
        with rawpy.imread(path) as rp:
            orig = rp.raw_image.copy()
        ok = (man["mode"] == "lossless" and man["fallback"]["requested_mode"] == "q050" and "lossy" not in man
              and err is None and len(warnings) == 1 and "lossless" in warnings[0]["message"]
              and np.array_equal(back, orig))
        check(f"fallback to lossless: {why}", ok, man.get("fallback", {}).get("reason", ""))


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
    code, ev, _ = cli("archive", shoot, "-o", arc, "--codec", codec, "--keep-tree", "--skip-existing", "--no-recursive")
    errs = [e for e in ev if e["event"] == "error"]
    check("cli --skip-existing refuses a different file with the same name", code == 1 and len(errs) == 1
          and ev[0]["total"] == 1, errs[0]["message"] if errs else "")

    shutil.copy2(src, os.path.join(sub, "A.dng"))
    code, ev, _ = cli("archive", shoot, "-o", os.path.join(base, "flat2"), "--codec", codec)
    check("cli refuses name clashes without --keep-tree", code == 2 and ev[0]["event"] == "fatal"
          and not os.path.exists(os.path.join(base, "flat2")))

    code, ev, _ = cli("restore", arc, "-o", os.path.join(base, "dng"), "--keep-tree")
    ok = code == 0 and os.path.exists(os.path.join(base, "dng", "A.dng")) and os.path.exists(os.path.join(base, "dng", "day2", "B.dng"))
    check("cli restore --keep-tree", ok)

    code, ev, _ = cli("verify", arc)
    check("cli verify", code == 0 and [e["event"] for e in ev].count("done") == 2)

    # --delete-originals: in-process, with the Recycle Bin replaced by a list
    trashed = []
    real = rawarch.send_to_trash
    rawarch.send_to_trash = trashed.append
    try:
        victim = os.path.join(base, "victim"); os.makedirs(victim)
        shutil.copy2(src, os.path.join(victim, "V.dng"))
        args = rawarch.argparse.Namespace(inputs=[victim], out=os.path.join(base, "varc"), mode="lossless", codec=codec,
                                          no_verify=False, thumbs=False, delete_originals=True, keep_tree=False,
                                          skip_existing=False, no_recursive=False, jobs=2)
        code = rawarch.cmd_archive(args, rawarch.Reporter(False))
    finally:
        rawarch.send_to_trash = real
    check("--delete-originals trashes only after a verified archive",
          code == 0 and trashed == [os.path.join(victim, "V.dng")] and os.path.exists(os.path.join(base, "varc", "V.rawa")))
    p = subprocess.run(CLI + ["archive", victim, "-o", base, "--delete-originals", "--no-verify"], capture_output=True, text=True)
    check("--delete-originals refused with --no-verify", p.returncode == 2 and os.path.exists(os.path.join(victim, "V.dng")))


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


def main():
    sys.stdout.reconfigure(errors="replace")              # messages with σ on a non-UTF-8 console
    codecs = [c for c in rawarch.CODECS if available(c)]
    with tempfile.TemporaryDirectory() as td:
        src, _ = synthetic_dng(os.path.join(td, "SYNTH_0001"))
        test_transform()
        test_lossy_transform()
        test_cfa_rejected(td)
        test_codecs(td, src, codecs)
        test_dark_scene(td, codecs)
        test_xtrans(td, codecs)
        if codecs:
            test_fallback(td, src, codecs[0])
            test_thumbnail(td, src, codecs[-1])
            test_cli(td, src, codecs[-1])
        if "licmt" in codecs:
            test_cancel(td, src)
    fails = results.count(False) + (len(rawarch.CODECS) - len(codecs))
    print("all end-to-end tests passed" if not fails else f"{fails} test(s) FAILED or SKIPPED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
