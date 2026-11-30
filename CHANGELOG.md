# Changelog — rawarch

Versions follow semantic versioning for the *tool*. The *archive format* has its own version number
(`format_version` in each archive's manifest: 1 = licmt payload, 2 = OpenZL payload). Readers must keep supporting
every format version for which archives exist.

## 1.1.0 — 2026-11-30
- **OpenZL codec** (`--codec openzl`): fast lossless compression through the OpenZL `zli` program, at its maximum
  level (22), after a reversible transform (CFA planes, row delta, zigzag). A few seconds per photo instead of minutes;
  archives are larger than with licmt (measured: −7 % CR3, −25 % ARW lossless, vs −13 % / −37 % with licmt).
  Combines with every mode. These archives are **format 2** (rawarch 1.0.x refuses them with a clear message);
  licmt archives are still format 1, identical to 1.0.x.
- The manifest records the payload codec and its version (`payload.codec`, `codec_version`; for OpenZL also the frame
  format version, level, profile and transform); decoding picks the codec from it.
- **GUI** (`rawarch_gui.py`, or `rawarch-gui` after `pip install .[gui]`; PySide6): source/output folders with drag &
  drop, subfolders, codec and mode with size and time estimates, thumbnails, delete originals (with confirmation),
  thumbnail grid, viewer with metadata, restore and verify, progress with ETA, stop/cancel, keeps the computer
  awake, summary with "Retry failed". Each job runs the CLI in a child process.
- New options: `--thumbs` (sidecar `NAME.rawa.jpg`, 1024 px, with EXIF and archive reference),
  `--delete-originals` (moves each RAW to the Recycle Bin/Trash only after its archive is verified; refused with
  `--no-verify`), `--skip-existing` and `--keep-tree` also for `restore`, `--no-recursive`, `--progress json`
  (one JSON event per line; `stop` / `cancel` on stdin; exit code 3 when cancelled).
- Two inputs that would produce the same output name are now an error before anything starts (exit code 2), instead
  of the second silently overwriting the first.
- `restore` writes `NAME.partial.dng` and renames it only when complete.
- Tool lookup (licmt and zli): `RAWARCH_LICMT` / `RAWARCH_ZLI`, next to the script, sibling project folder,
  `../dist/<windows|macos|linux>/`, `PATH`. A missing or incompatible tool is a clear error per command, not a crash.
- pidng 4.0.9 (pure-Python part, MIT licence) is included in `rawarch_vendor/`: no C compiler needed on Windows, and
  the same DNG writer on every system. New dependencies: Pillow, send2trash.
- Tests: `tests/test_end_to_end.py` covers both codecs × all modes and the new CLI options; `tests/test_gui.py`
  (pytest-qt) drives the GUI with real jobs.

## 1.0.2 — 2026-11-30
- Windows: finds `licmt.exe` (next to the script, in the sibling `../licmt` project or on `PATH`).
- Works with licmt 1.1.0 (threads, native Windows build); bitstream LICT 1 unchanged.

## 1.0.1 — 2026-11-30
- Fix: the "added error" reported in lossy modes is now measured on the visible image area only. Before, it also
  included masked borders and padding (e.g. ~3.75 M zero-valued padding pixels in Sony ARW files), which produced
  absurd values such as 98σ. Compressed data and archive format are unchanged.

## 1.0.0 — 2026-11-30
First versioned release. Archive format **1**. Requires licmt with bitstream **LICT 1**.
- Modes: `lossless`, `q025`, `q050` (noise-proportional quantization with a per-file noise model).
- Commands: `archive`, `restore` (to DNG), `verify`, `info`; recursive folders, `--keep-tree`.
- Archives are ZIP files: manifest with SHA-256 of original file and of decoded pixels, full metadata JSON,
  verbatim CR3 metadata blocks, compressed pixels.
- Automatic end-to-end verification before an archive gets its final name (`.rawa.partial` until verified).
- DNG originals (e.g. DJI): colour profile, BaselineExposure, NoiseProfile and OpcodeList lens corrections are
  stored and written back into the restored DNG (`dng_tags.json`).
- Lossy modes process images in row blocks (≈2 GB RAM for 100 MP files); saturated pixels are preserved exactly.
- Restored DNGs never contain duplicate tags; mode recorded in ImageDescription.
- licmt is a separate project: located via `RAWARCH_LICMT`, alongside the script, `../licmt/licmt` or `PATH`;
  its version is checked at startup and recorded in every archive.
- End-to-end test on a synthetic DNG (`tests/test_end_to_end.py`).

### Note on pre-1.0 archives
Archives produced during development (before this release) use the same format 1 and remain readable.
DJI/DNG archives made before DNG-tag passthrough lack `dng_tags.json`: re-archive them if the originals still exist.
