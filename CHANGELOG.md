# Changelog — rawarch

Versions follow semantic versioning for the *tool*. The *archive format* has its own version number
(`format_version` in each archive's manifest, currently 1). Readers must keep supporting every format version
for which archives exist.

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
