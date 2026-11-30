#!/usr/bin/env python3
"""
End-to-end test for rawarch. Needs licmt (../licmt, ../dist/<os>, PATH or RAWARCH_LICMT) and zli, the OpenZL CLI
(../openzl, ../dist/<os>, PATH or RAWARCH_ZLI). A codec whose tool is missing is reported as SKIPPED, and the run fails.

Builds small synthetic DNGs with realistic sensor noise, then:
  - for each codec and mode: archive -> verify -> restore -> check the restored DNG against the source;
  - OpenZL payload transform: exact round trip on arbitrary 16-bit data;
  - thumbnail sidecar (.rawa.jpg) with date and archive reference;
  - CLI: --progress json, --skip-existing, --no-recursive, name clashes, --delete-originals, cancel.
Runs in about a minute.
"""
import json, os, shutil, subprocess, sys, tempfile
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


def synthetic_dng(path_noext, h=512, w=768, gain=0.5, read=9.0, black=512, white=16383, seed=7):
    from rawarch_vendor.pidng.core import RAW2DNG, DNGTags, Tag
    from rawarch_vendor.pidng.defs import PhotometricInterpretation, CalibrationIlluminant
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    scene = 300 + 9000 * (xx / w) * (0.5 + 0.5 * np.sin(yy / 23.0) ** 2)      # gradients and texture
    scene[100:180, 200:330] = 15500                                             # near-saturated block
    scene[300:420, 500:700] = 40                                                # deep shadow
    cfa = np.where((yy % 2 == 0) & (xx % 2 == 0), 0.55, np.where((yy % 2 == 1) & (xx % 2 == 1), 0.7, 1.0))
    sig = scene * cfa
    noisy = sig + rng.normal(0, 1, sig.shape) * np.sqrt(gain * sig + read ** 2)
    raw = np.clip(np.round(noisy + black), 0, white)
    raw[120:140, 220:240] = white                                               # truly clipped pixels
    raw = raw.astype(np.uint16)
    t = DNGTags()
    t.set(Tag.ImageWidth, w); t.set(Tag.ImageLength, h); t.set(Tag.TileWidth, w); t.set(Tag.TileLength, h)
    t.set(Tag.PhotometricInterpretation, PhotometricInterpretation.Color_Filter_Array)
    t.set(Tag.SamplesPerPixel, 1); t.set(Tag.BitsPerSample, 16)
    t.set(Tag.CFARepeatPatternDim, [2, 2]); t.set(Tag.CFAPattern, [0, 1, 1, 2])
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
            if codec == "licmt":
                ok &= man["format_version"] == 1 and P["codec"] == "licmt" and P["codec_version"] and P["lict_bitstream"] == 1
            else:
                ok &= man["format_version"] == 2 and P["codec"] == "openzl" and P["codec_version"] \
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
    check("openzl transform round trip (random, extremes, wraparound)", ok)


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
    codecs = [c for c in rawarch.CODECS if available(c)]
    with tempfile.TemporaryDirectory() as td:
        src, _ = synthetic_dng(os.path.join(td, "SYNTH_0001"))
        test_transform()
        test_codecs(td, src, codecs)
        if codecs:
            test_thumbnail(td, src, codecs[-1])
            test_cli(td, src, codecs[-1])
        if "licmt" in codecs:
            test_cancel(td, src)
    fails = results.count(False) + (len(rawarch.CODECS) - len(codecs))
    print("all end-to-end tests passed" if not fails else f"{fails} test(s) FAILED or SKIPPED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
