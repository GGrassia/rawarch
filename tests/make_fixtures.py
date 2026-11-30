#!/usr/bin/env python3
"""
Builds the format-1 compatibility fixtures in tests/fixtures/ (run once, with the code that writes format 1).

Archives made by rawarch before 1.1.0 must keep decoding to the same pixels forever: tests/test_compat.py decodes
these files with the current code and compares against expected.json. Do not regenerate them after a format change.

  python tests/make_fixtures.py [OLD_RAWARCH_PY]     e.g. git show 28dd9ea:rawarch.py > /tmp/old/rawarch.py
"""
import importlib.util, json, os, shutil, sys, tempfile, zipfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, ".."))
if len(sys.argv) > 1:                                    # archive with an older rawarch.py (e.g. the 1.0.2 release)
    spec = importlib.util.spec_from_file_location("rawarch", os.path.abspath(sys.argv[1]))
    rawarch = importlib.util.module_from_spec(spec); spec.loader.exec_module(rawarch)
else:
    import rawarch  # noqa: E402
from test_end_to_end import synthetic_dng  # noqa: E402


def main():
    fx = os.path.join(here, "fixtures")
    os.makedirs(fx, exist_ok=True)
    expected = {}
    with tempfile.TemporaryDirectory() as td:
        src, _ = synthetic_dng(os.path.join(td, "SYNTH_F1"))
        for mode in ("lossless", "q050"):
            out, *_ = rawarch.archive_one(src, os.path.join(td, mode), mode, 2, True)   # 1.0.x: always licmt
            with zipfile.ZipFile(out) as z:
                man = json.loads(z.read("manifest.json"))
            assert man["format_version"] == 1, "fixtures must be format 1"
            dst = os.path.join(fx, f"format1_{mode}.rawa")
            shutil.copyfile(out, dst)
            expected[os.path.basename(dst)] = {"mode": mode, "sha256_pixels_payload": man["raw"]["sha256_pixels_payload"],
                                               "sha256_pixels_original": man["raw"]["sha256_pixels_original"],
                                               "made_by": man["software"]["rawarch"]}
    with open(os.path.join(fx, "expected.json"), "w") as f:
        json.dump(expected, f, indent=1)
    print(json.dumps(expected, indent=1))


if __name__ == "__main__":
    main()
