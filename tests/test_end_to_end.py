#!/usr/bin/env python3
"""
End-to-end test for rawarch (needs a built licmt: ../licmt/licmt, PATH, or RAWARCH_LICMT).

Builds a small synthetic DNG with realistic sensor noise, then for each mode:
archive -> verify -> restore -> check the restored DNG against the source.
Runs in well under a minute on one core.
"""
import os, sys, tempfile
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, ".."))
import rawarch  # noqa: E402


def synthetic_dng(path_noext, h=512, w=768, gain=0.5, read=9.0, black=512, white=16383, seed=7):
    from pidng.core import RAW2DNG, DNGTags, Tag
    from pidng.defs import PhotometricInterpretation, CalibrationIlluminant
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
    t.set(Tag.BaselineExposure, [[35, 100]])
    w_ = RAW2DNG(); w_.options(t, path="", compress=False); w_.convert(raw, filename=path_noext)
    return path_noext + ".dng", raw


def main():
    import rawpy, tifffile
    fails = 0
    with tempfile.TemporaryDirectory() as td:
        src, raw = synthetic_dng(os.path.join(td, "SYNTH_0001"))
        for mode in ("lossless", "q025", "q050"):
            arcdir, outdir = os.path.join(td, "arc_" + mode), os.path.join(td, "dng_" + mode)
            out, si, so, dt, err = rawarch.archive_one(src, arcdir, mode, 2, True)
            rawarch.verify_one(out, 2, quiet=True)
            dng, man = rawarch.restore_one(out, outdir, 2)
            back = rawpy.imread(dng).raw_image_visible
            orig = rawpy.imread(src).raw_image_visible
            ok = back.shape == orig.shape
            if mode == "lossless":
                ok &= bool(np.array_equal(back, orig))
                detail = "pixels identical" if ok else "PIXELS DIFFER"
            else:
                ok &= err is not None and err < (0.13 if mode == "q025" else 0.25)
                ok &= bool(np.array_equal(back == 16383, orig == 16383))       # clipping preserved exactly
                detail = f"added error {err:.3f} sigma, saturation preserved: {np.array_equal(back == 16383, orig == 16383)}"
            tags = tifffile.TiffFile(dng).pages[0].tags
            be = tags.get("BaselineExposure")
            ok &= be is not None and tuple(be.value) == (35, 100)                  # DNG tag passthrough
            print(("PASS " if ok else "FAIL ") + f"{mode:8s} {si/1e6:.2f} -> {so/1e6:.2f} MB  {detail}")
            fails += not ok
    print("all end-to-end tests passed" if not fails else f"{fails} test(s) FAILED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
