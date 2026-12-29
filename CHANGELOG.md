# Changelog — rawarch

Versions follow semantic versioning for the *tool*. The *archive format* has its own version number
(`format_version` in each archive's manifest: 1 = rawarch 1.0.x, 2 = RAW archives of rawarch 1.1.0–1.2.0, 3 = TIFF
archives of rawarch ≥ 1.2.0, 4 = RAW archives of rawarch ≥ 1.3.0). Readers must keep supporting every format version
for which archives exist.

## 1.4.0 — 2026-12-28
Cascading fallback for the lossy modes and clipping-aware noise estimation. Archive format unchanged (RAW format 4,
TIFF format 3): archives written by 1.4.0 decode as before in 1.3.x.

### Fallback
- When the requested q mode exceeds its error limit, rawarch now falls back to the next less lossy mode instead of
  going straight to lossless: `q100` → `q050` → `q025` → `lossless` (`q050` → `q025` → `lossless`, `q025` →
  `lossless`). The first mode within the limit is written, with a warning and the `OK` line ending in "in q050
  invece di q100" (or the chosen mode); lossless only when no q mode passes.
- The manifest keeps `mode` as the mode actually written and extends `fallback` with `rejected`, the ordered list of
  refused candidates with their reasons; `reason` is still the failure of the requested mode (or the noise fit).
  `fallback.requested_mode` remains what `archive_settings` uses to recognise the same request on re-runs.

### Noise estimation
- `fit_noise` now detects saturation per CFA phase as the minimum between the observed maximum of that phase and
  the declared `white_level`, and excludes blocks containing saturated pixels before computing block variances.
  This fixes negative `g` estimates on bright frames with clipped highlights whose channel clipping is below the
  declared white level, e.g. Nikon D90 green phases clipping at 3840/3851 while `white_level` is 4095 (DSC_0005,
  DSC_0044). Diagnostics record `blocchi_saturi_esclusi` and `soglie_saturazione` in `noise_fit`.
- `_fit_levels` ignores non-positive/non-finite variance bins instead of giving them unbounded weight.
- Note: on low-read-noise scenes in deep shadows (e.g. D90 DSC_0001), `q100` can still exceed the 0.32σ band limit
  because rounding to integer DN is comparable to σ; the cascade now moves those files to `q050`, where the
  `min_step = 1 DN` linear branch stores shadows exactly.

### GUI
- Viewer shows the requested mode when a fallback occurred; the log line reports the actual mode instead of always
  saying "lossless".
- New **Compress in place (output = source folder)** checkbox under Output folder: locks the output folder to the
  source folder, so archives are written next to the originals (and restore writes next to the archives); works with
  subfolders (`--keep-tree`); non-RAW/TIFF files are ignored and left untouched; unticking restores the previous
  output folder. The state is remembered in the settings.
- Size and time estimates updated from the benchmark files and the 405-file Nikon D90 folder (licmt/openzl ratios);
  the estimate label now shows the expected percentage reduction inline, e.g. `(from 145.6 GB, -49%)`, and its
  tooltip adds the caveat that camera, ISO and fallback affect the real size.

### Delete originals
- `--delete-originals` / GUI **Delete originals after compressing** now deletes originals permanently with
  `os.remove` instead of moving them to the Trash/Recycle Bin (not available across SSD/HDD mounts or network
  shares); the checkbox label is red, the confirmation explains the permanent deletion, and the original is still
  removed only after its archive has been verified and published. The unused `send2trash` dependency was dropped.
  `done` events and the log say `deleted` / "originale eliminato"; skipped or failed files are never deleted.

### Parallelism
- `-j` / **Parallel jobs** now applies to both codecs in `archive`: OpenZL (`zli` is single-thread per file) processes
  `-j` files concurrently in threads, while licmt keeps using `-j` as internal threads per file. GUI label and RAM/time
  estimates updated (OpenZL workers are memory-hungry on large sensors; fewer jobs on network bottlenecks);
  OpenZL time estimate now scales with total input size (0.35-0.75 s/MB per core depending on mode) and effective
  concurrency (saturates around 0.8x logical cores, so 16 logical/8 physical SMT cores do not give 16x). Progress
  events now support multiple active files and cancel kills every running zli/licmt child. `restore`/`verify` with
  OpenZL remain sequential. End-to-end test added for parallel OpenZL archiving.

### Restore naming
- On a name conflict `restore` now writes `NOME_d.EXT`, then `NOME_d2.EXT`, `NOME_d3.EXT`, ... instead of
  `restored_NOME.EXT` (and no longer fails when both names exist); existing files are never replaced.
  `--skip-existing` recognises an original with an existing `_d`/`_dN` restore and skips it. The CLI end-to-end tests
  cover in-place archive/restore on local mixed folders (RAW/TIFF plus non-RAW files, subfolders, reruns).

## 1.3.1 — 2026-12-24
Existing files are never overwritten, also when the output folder is the input folder. Archive format unchanged
(RAW format 4, TIFF format 3): archives of 1.3.0 and 1.3.1 are interchangeable.

### Fixed
- **`restore` overwrote existing files without warning**, including the originals when restoring into their folder:
  a TIFF always (same name), a DNG original on case-insensitive file systems (`DJI_0001.DNG`). If the destination name
  exists, the file is now restored as `restored_NAME` (`restored_IMG_0001.dng`); if that exists too, the file is
  reported as an error and nothing is replaced. With `--skip-existing`, a destination that is the archived original
  itself (same size and SHA-256 as in the manifest) does not count as already restored.
- **`archive` replaced an existing `.rawa`** when run again without `--skip-existing`, for example a lossless archive
  with a lossy one. Now an existing archive of the same original with the same settings (format version, codec,
  requested mode, dithering) is skipped, also without `--skip-existing`; with different settings the new archive is
  written as `NAME_<ozl|licmt>_<ll|q025|q050|q100>[_nodither].rawa` and `NAME.rawa` is left as it is. A different file
  with the same name also goes to the settings name; if that is taken too, it is an error. Restoring such an archive
  gives `NAME_ozl_q050.dng`, so it does not collide with the restore of `NAME.rawa`.
- The final rename of an archive or restored file refuses an existing destination, and a failed write leaves no
  `.partial` behind.

### Packaging
- Windows build: the GUI smoke test stopped the GUI with `os.killpg`, which does not exist on Windows; now `taskkill /T`.
- Linux: `--appimage` (`build.py`, `build-linux-docker.*`) also builds `rawarch-<version>-linux-x64.AppImage` from a
  PyInstaller one-folder build (no unpacking at every start), with icon and desktop entry, smoke-tested like the
  single-file executable. appimagetool 1.9.1 is pinned by SHA-256 in `Dockerfile.linux`.
- README: download section for the Windows and Linux release files.

## 1.3.0 — 2026-12-22
Subtractive dithering for the lossy modes and the new `q100` mode (1.0 σ). RAW archives are format **4**, which
rawarch 1.2.x refuses instead of misreading; format 1/2 archives (including format 2 without dithering) decode
exactly as before. TIFF archives remain format 3. rawarch 1.3.0 reads formats 1–4.

### Dithering (format 4)
- **On by default in every q mode** (`q025`, `q050`, `q100`); `--no-dither` turns it off. Applied in the
  variance-stabilized domain T, before rounding and before any codec layout: encode
  `q = round_half_even(T/k + d_i)`, decode `T' = (q − d_i)·k` then the Part A inverse, round to integer DN and clip.
  The error in T stays within ±k/2, now uniform and uncorrelated with the image (RMS k/√12: 0.144σ at q050, 0.289σ
  at q100), removing bias and banding in faint smooth areas. Saturated pixels (`raw ≥ white`) are never dithered and
  still decode to exactly white; `qmin` is computed after dithering over unsaturated pixels only.
- **Generator (bit-exact everywhere, counter-based SplitMix64, 64-bit wrapping):** for sensor pixel index
  `i = y·W + x` on the full `raw.shape` array (masked margins included, before payload padding), seed = first 8 bytes
  of the original file's SHA-256 as big-endian uint64, `z = seed + (i+1)·0x9E3779B97F4A7C15`, two SplitMix64 mixing
  steps, `h = z XOR (z >> 31)`, `d_i = ((h >> 40) + 0.5)/2^24 − 0.5` (top 24 bits, exact in double). Known-answer
  values (seed 0, i = 0/1/2/1000; seed `0x0123456789ABCDEF`, i = 0/123456789) and the full normative definition are
  in [`docs/ARCHIVE_FORMAT.md`](docs/ARCHIVE_FORMAT.md). Scalar and NumPy implementations agree bit for bit.
- **Manifest and compatibility:** `lossy.dither = {"algorithm": "splitmix64_u24_subtractive", "seed": "0x…16 hex…",
  "index": "row_major_sensor"}` and top-level `required_features = ["dither_splitmix64_u24"]` when dithering is used.
  Missing `dither` or `"dither": null` means none. Readers refuse unknown `required_features`, unknown dither
  algorithm/index, a malformed seed or one not matching `original.sha256`, and inconsistent manifests; unknown
  features are refused with a clear message before decoding.
- **Reproducibility:** `created` is now the original file's mtime in UTC and ZIP entries have fixed timestamps, so the
  same original archived twice with the same tool versions gives byte-identical `.rawa` files. The output is
  independent of row-block size, thread count and codec (quantized indices, manifest `lossy` block and decoded pixels
  are identical; codec changes only the compressed payload).

### New mode q100
- Step 1.0 σ (`k = 1.0`), dithered by default; fallback to lossless above **0.32σ** in the worst band (≥ 0.5 % of the
  pixels), in continuity with 0.11σ for q025 and 0.20σ for q050. No sample file below fell back.
- CLI/help, GUI mode selector and documentation updated; `--no-dither` added for comparisons.

### Measured (OpenZL, default codec, verification included)
Two real ARW files available on this machine (all sample files present); sizes in MB, added error and per-band RMS
error in σ (bands are those of `lossy.error_by_band`; worst band counts only bands with ≥ 0.5 % of pixels). Dithering
costs 0.5–4.9 % in size at q050; q100 is 18–28 % smaller than dithered q050.

| File | Mode | Size MB | mean σ | ≤0 DN | 1–9 | 10–99 | 100–999 | 1000+ |
|---|---|---|---|---|---|---|---|---|
| Sony ARW 33 MP (`DSC09167.ARW`) | q050 no dither | 18.38 | 0.1372 | 0.0000 | 0.1743 | 0.1468 | 0.1445 | 0.1442 |
| | q050 dither | 19.29 | 0.1373 | 0.0000 | 0.1743 | 0.1473 | 0.1447 | 0.1438 |
| | q100 (dither) | 13.91 | 0.2737 | 0.0041 | 0.3041 | 0.2904 | 0.2889 | 0.2875 |
| Sony ARW 33 MP (`_DSC0499.ARW`) | q050 no dither | 17.47 | 0.1447 | 0.0000 | 0.2174 | 0.1461 | 0.1449 | 0.1443 |
| | q050 dither | 17.56 | 0.1448 | 0.0000 | 0.1859 | 0.1490 | 0.1448 | 0.1445 |
| | q100 (dither) | 14.39 | 0.2889 | 0.1021 | 0.3006 | 0.2913 | 0.2889 | 0.2887 |

- q100 worst band with ≥ 0.5 % pixels: 0.290/0.291σ (limit 0.32σ); theory k/√12 = 0.289σ. Every band, including the
  smallest ones, is ≤ 0.32σ on both files.
- Bias test: synthetic sub-step gradient in T at k = 1 without dither has max |band mean| 0.475; with dithering
  6.3·10⁻³, below the 3·k/√12/√n tolerance (8.7·10⁻³) in every band. Generator KATs pass in scalar and NumPy.
- Tests added to `tests/test_end_to_end.py` (KAT, T-domain error bound, saturated pixels, bias, q100 per-band limits,
  byte-identical archives across runs/CHUNK/jobs, codec-independent pixels, manifest refusals) and
  `tests/test_compat.py` / `tests/fixtures/format2_q050.rawa` (format 2 without dither decodes to its stored
  fingerprint; format 1 fixtures unchanged). Sources and verification notes: `docs/ARCHIVE_FORMAT.md`.

## 1.2.0 — 2026-12-02
TIFF sources. RAW archives are unchanged and still written as format 2, so rawarch 1.1.x keeps reading them; TIFF
archives are format **3**, which rawarch 1.1.x refuses instead of misreading. licmt is unchanged.

### New: TIFF sources (lossless, OpenZL)
- `archive` takes `.tif`/`.tiff` next to the RAW files: grey or RGB, 8 to 64 bits per sample, unsigned, signed or
  float, any compression tifffile and imagecodecs decode (none, LZW, ZIP, JPEG...), strips or tiles, chunky or planar,
  either byte order, BigTIFF. `restore` gives back a TIFF with the original name, the same pixels (SHA-256 over the
  samples, floats bit for bit) and the same tags: the image IFD and the EXIF, GPS and Interoperability IFDs are copied
  byte for byte (ICC, XMP, IPTC, Photoshop resources included). The restored TIFF is uncompressed.
- Refused with an error, nothing dropped silently: several pages or images, SubIFDs, Photoshop layers, extra samples
  (alpha, masks), palette, CMYK, Lab, other bit depths.
- Lossless only, OpenZL only: q modes assume the noise of a linear raw sensor. `--mode q025/q050` on a TIFF archives it
  lossless and records `fallback` (a mixed folder: RAW lossy, TIFF lossless); `--codec licmt` uses openzl for TIFFs.
- Payload transform: channel planes stacked, row delta, zigzag, at the sample width (OpenZL profiles `u8`, `le-u16`,
  `le-u32`, `le-u64`); floats first mapped to order-preserving integers. Measured on synthetic images: 16-bit RGB
  export 68 % of the uncompressed size (TIFF ZIP + predictor: 79 %), 8-bit RGB 33 % (39 %), 16-bit grainy B/W scan
  81 %, float32 astro stack ~70 %. Byte-plane shuffling and a MED predictor were tried and gained ≤ 1 %.
- Thumbnails (`--thumbs`) and GUI previews from the pixels; dark linear data stretched automatically.
- Fix: a greyscale TIFF passed directly on the command line was read by LibRaw as a Bayer mosaic and archived as one
  (restored to a DNG with invented colours). TIFFs now always take the TIFF path.

### Dependencies
- `imagecodecs` (`imagecodecs==2026.11.11` in the single-file builds): tifffile alone cannot read LZW, JPEG or
  floating-point-predictor TIFFs.

## 1.1.0 — 2026-11-30
Archive format **2** for every new archive (lossless included); format 1 archives still decode exactly as with 1.0.x
(checked by `tests/test_compat.py` on archives made by 1.0.2). rawarch 1.0.x refuses format 2 archives instead of
misreading them. licmt and its bitstream (LICT 1) are unchanged.

### Fix: lossy modes over-quantized deep shadows
- The 1.0.x transform `T = (2/g)·sqrt(g·(S+o) + r)` used an offset `o = max(200, 6·sqrt(r))` to keep values below black
  valid, but `o` also entered the noise term: near black the step was k·sqrt(g·o + r) instead of k·sqrt(r). The
  reported mean error hid it. New transform **`anscombe_c1`**: the same root for S ≥ 0 and, below black, a straight
  line with the same value and slope at S = 0, so the step is k·σ at every level. Recorded as `lossy.transform`;
  archives without it decode with the old `offset_v1` transform and their stored `o`.
- New `lossy.error_by_band`: share of pixels and RMS added error (σ) for the bands ≤0, 1–9, 10–99, 100–999, 1000+ DN
  above black. The CLI prints the worst band (among those with ≥ 0.5 % of the pixels) next to the mean.
- Measured on the visible area, per band (worst band with ≥ 0.5 % of pixels; limits 0.20σ for q050, 0.11σ for q025):

  | File | q050 1.0.2 | q050 1.1.0 | q025 1.0.2 | q025 1.1.0 |
  |---|---|---|---|---|
  | Nikon D3S ISO 3200 (`iss030e122639.NEF`) | 1.28σ (≤0 DN), 0.74σ (1–9) | 0.18σ | 0.42σ (1–9) | 0.08σ |
  | Nikon D4 ISO 6400 (`iss042e297200.NEF`) | 1.00σ (≤0), 0.98σ (1–9) | 0.15σ | 1.00σ (≤0), 0.47σ (1–9) | 0.09σ |
  | Fujifilm X-T1 X-Trans (`sample.RAF`) | — (unsupported) | 0.15σ | — | 0.09σ |
  | Canon EOS R5 ISO 4000 (`7002764180.cr3`) | 0.26σ (10–99) | 0.14σ | 0.13σ (10–99) | 0.07σ |
  | Sony ARW ISO 100 (`95287866….arw`) | 0.29σ (10–99) | 0.15σ | 0.16σ (10–99) | 0.09σ |
  | Fujifilm X-T5 X-Trans, compressed RAF (`8287569312.raf`) | — (unsupported) | 0.15σ | — | 0.09σ |
  | DJI / Hasselblad L3D-100c DNG (`DJI_…_0342_D.DNG`) | 0.16σ (100–999) | 0.15σ | 0.09σ (1000+) | 0.09σ |

  The CR3 was affected as predicted (1.0.2 q050: 0.46σ at ≤0 DN, 0.26σ at 10–99 DN), less than the NEFs because
  under 9 % of its pixels are within 100 DN of black. The DJI file has almost no pixels near black.
- **Minimum step of 1 DN** (`lossy.min_step`, written as 1): below the level where k·σ reaches 1 DN the transform
  continues as a straight line with a step of exactly 1 DN (`anscombe_c1` with a knee, see ARCHIVE_FORMAT.md).
  Raw values are integers, so a finer step rounds nothing away; those pixels are still stored exactly, in fewer
  bits. Decoded pixels are identical with and without it (same error in every band on all 7 test files). Saving,
  q025: D3S −4.5 % licmt / −3.3 % OpenZL, D4 −1.5 % / −1.5 %, Sony ARW −0.1 % / −2.3 %; q050 and the CR3, X-T1,
  X-T5 and DJI files (read noise ≥ 1.8 DN): within ±0.3 %.
- **Fallback to lossless.** A q mode file is written lossless, with a warning, when its noise model cannot be fitted
  (before: an error, file not archived) or when its worst band (≥ 0.5 % of the pixels) exceeds 0.11σ for q025 or
  0.20σ for q050. No lossy archive leaves the limits. The manifest records `fallback` (`requested_mode`, `reason`);
  the CLI `OK` line ends with "in lossless invece di q0xx", the `done` event carries `mode` and `fallback`. None of
  the 7 test files triggers it (worst: 0.176σ q050, 0.092σ q025).
- **Lossy archives get larger**, as expected (archive sizes, MB, 1.0.2 → 1.1.0):

  | File | licmt q025 | licmt q050 | OpenZL q025 | OpenZL q050 |
  |---|---|---|---|---|
  | D3S ISO 3200 NEF (12 MP, 10.7 MB) | 4.83 → 6.62 (+37 %) | 3.32 → 5.38 (+62 %) | 5.53 → 7.28 (+32 %) | 4.42 → 6.26 (+42 %) |
  | D4 ISO 6400 NEF (16 MP, 17.2 MB) | 6.68 → 9.22 (+38 %) | 4.77 → 7.31 (+53 %) | 8.07 → 10.37 (+29 %) | 6.04 → 8.38 (+39 %) |
  | X-T1 RAF (16 MP, 33.8 MB) | — → 11.55 | — → 9.53 | — → 13.92 | — → 11.82 |

  Lossless sizes are unchanged. Both NEFs are dark, high-ISO scenes (≈ 70 % of pixels within 100 DN of black), the
  worst case for the increase. 1.1.0 sizes on the owner's files (archive MB; lossless / q025 / q050):

  | File | licmt | OpenZL |
  |---|---|---|
  | Canon EOS R5 CR3 (45 MP, 58.1 MB) | 50.13 / 24.74 / 18.97 | 54.17 / 29.61 / 22.77 |
  | Sony ARW (33 MP, 44.4 MB) | 27.78 / 20.62 / 16.53 | 33.44 / 25.12 / 21.40 |
  | Fujifilm X-T5 compressed RAF (40 MP, 39.3 MB) | 36.04 / 26.95 / 21.96 | 34.44 / 31.43 / 30.27 |
  | DJI / Hasselblad DNG (100 MP, 121.2 MB) | 107.29 / 52.83 / 40.61 | 112.91 / 67.63 / 54.90 |

- **Editing test** (each file decoded as original, q025, q050 and 1.0.2 q050, developed identically by LibRaw and
  pushed +4 EV and +7 EV, 600 px shadow crops): the differences from the original look like fine, even grain, with no
  banding or blotches. Added noise in the pushed crops: q025 ≤ 0.4 %, q050 ≤ 1.5 %; 1.0.2 q050 up to 6.7 % (D3S at
  +7 EV).
- Old lossy archives are never rewritten. Re-archive dark photos from the originals if you still have them.

### Fujifilm X-Trans
- 6×6 X-Trans sensors are accepted (CFA check: n×n with n ∈ {2, 6}, exactly R, G and B; everything else is refused
  with a clear message). `raw.cfa_repeat` records [2, 2] or [6, 6].
- Payload layout recorded in `payload.layout` with `payload.shape`: licmt always uses its 2×2 mode `-b`
  (`bayer2x2`); OpenZL splits X-Trans into 36 phase planes (`phase6x6`) before the row delta. sample.RAF pixel
  stream: licmt 17.19 MB, OpenZL 19.93 MB (2×2 planes: 23.85 MB; uncompressed in the RAF: 32.91 MB). Padding (edge
  replication to a multiple of the layout's cell) now happens in the codec layer.
- Black levels per phase of the n×n pattern, relative to the visible origin.
- Noise model: new generic estimator over pairs of adjacent pixels of the same colour (horizontal, vertical,
  diagonal), each pixel in at most one pair; per-pair-type variance in flat blocks, same level bands and 5th-percentile
  fit as before. On camera Bayer files it agrees with the 1.0.x G1−G2 fit within 1.5 % (D3S: g +0.7 %, r +1.5 %; D4:
  g −0.6 %, r 0.0 %; Canon R5 CR3: g −0.1 %, r −1.3 %; Sony ARW: g +1.5 %, r 0.0 %); on synthetic X-Trans and Bayer
  images it recovers the true model. **Exception: the DJI DNG** (g +21 %, r +13 %). Its pixels were processed in the
  drone (values in steps of 3 DN; neighbouring same-colour pixels have 40–65 % correlated noise, against < 1 % on the
  CR3), so any estimator built on neighbour differences reads less noise than there is, by an amount that depends on
  the direction of the pair. Both fits underestimate it; the step is then finer than intended, the safe direction.
  The 1.0.x fit is kept as `fit_noise_g1g2` for comparison.
- Restored DNG: `CFARepeatPatternDim` [6, 6], 36-byte `CFAPattern`, `BlackLevelRepeatDim` [1, 1] with one value when
  all channels are equal (else [6, 6]). sample.RAF (X-T1) and X-T5: lossless round trip identical
  (`raw_image_visible` and `raw_pattern` through rawpy), both codecs; the same holds for the CR3, ARW and DJI files.
  On the X-T5, OpenZL beats licmt (34.4 vs 36.0 MB lossless), unlike the X-T1. Not yet checked by hand in Lightroom,
  darktable or RawTherapee.
- RAF metadata: the RAF header (six big-endian uint32 at byte 84) gives the embedded JPEG, whose EXIF fills
  `core_exif`; the RAF header, the CFA header block and the EXIF block are stored verbatim in `metadata_blobs/`.
  Tested on an uncompressed RAF (X-T1) and a compressed one (X-T5: 39.3 MB file, 40 MP); both give make, model,
  lens and exposure in `core_exif`.

### OpenZL codec, now the default
- **OpenZL codec**: fast lossless compression through the OpenZL `zli` program, at its maximum
  level (22), after a reversible transform (phase planes, row delta, zigzag). A few seconds per photo instead of
  minutes; archives are larger than with licmt (measured: −7 % CR3, −25 % ARW lossless, vs −13 % / −37 % with licmt).
  Combines with every mode. **Default codec** of CLI and GUI; licmt (`--codec licmt`) is the experimental high-ratio
  codec.
- The manifest records the payload codec and its version (`payload.codec`, `codec_version`; for OpenZL also the frame
  format version, level, profile and transform); decoding picks the codec from it.

### Other
- **Single-file executables** (`packaging/`): one file per system with Python, libraries, GUI, licmt and zli inside;
  no arguments opens the GUI, a command runs the CLI. `build-windows.ps1`, `build-linux-docker.ps1` / `.sh` (Ubuntu
  22.04, glibc ≥ 2.35) and `build-unix.sh` (Linux or macOS natively). Each build checks licmt's conformance tests,
  smoke-tests the result (both codecs, Bayer and X-Trans, lossless pixels compared, `--progress json`, fallback, GUI
  start) and writes a SHA-256. Tool lookup checks the tools bundled in the executable first (after the environment
  variables); the GUI runs its jobs as a second copy of the same executable.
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
- Tests: `tests/test_end_to_end.py` covers both codecs × all modes and the new CLI options, the `anscombe_c1`
  transform (knee and continuity with and without the minimum step, monotonicity, error within one step, exact below a
  knee with a step ≤ 1 DN, saturation), a dark astro-like scene with
  per-band limits, a synthetic X-Trans DNG (round trip, noise model, lossy limits, restored pattern) and the CFA check;
  `tests/test_compat.py` decodes format 1 fixtures made by rawarch 1.0.2 (`tests/fixtures/`, built once by
  `tests/make_fixtures.py`); `tests/test_gui.py` (pytest-qt) drives the GUI with real jobs.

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
