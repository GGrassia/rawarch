#!/usr/bin/env python3
"""
Backward compatibility: format-1 archives (made by rawarch 1.0.x) and the format-2 archive without dithering (made by
rawarch 1.2.0) in tests/fixtures/ must decode, verify and restore to exactly the recorded pixels. Needs licmt/zli as
written in the archives.
"""
import json, os, sys, tempfile
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, ".."))
import rawarch  # noqa: E402


def main():
    import rawpy
    fx = os.path.join(here, "fixtures")
    with open(os.path.join(fx, "expected.json")) as f:
        expected = json.load(f)
    fails = 0
    with tempfile.TemporaryDirectory() as td:
        for name, exp in expected.items():
            path = os.path.join(fx, name)
            man, _, _, raw = rawarch.decode_archive(path, 2)
            fmt = exp.get("format_version", 1)
            ok = man["format_version"] == fmt and rawarch.sha256_array(raw) == exp["sha256_pixels_payload"]
            dng, _ = rawarch.restore_one(path, os.path.join(td, name), 2)
            vt, vl, vh, vw = man["raw"]["visible_top_left_h_w"]
            with rawpy.imread(dng) as rp:
                ok &= bool(np.array_equal(rp.raw_image_visible, raw[vt:vt + vh, vl:vl + vw]))
            print(("PASS " if ok else "FAIL ") + f"{name}  format {fmt} {exp['mode']} decodes to the recorded fingerprint")
            fails += not ok
    print("all compatibility tests passed" if not fails else f"{fails} test(s) FAILED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
