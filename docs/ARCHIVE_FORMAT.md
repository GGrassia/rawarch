# rawarch archive format, versions 1, 2 and 3 (`.rawa`)

| `format_version` | Written by | Readable by | Source | Payload codec | Lossy transform | CFA |
|---|---|---|---|---|---|---|
| 1 | rawarch 1.0.0 – 1.0.2 | rawarch ≥ 1.0.0 | camera RAW | licmt (`raw.lict`) | `offset_v1` | Bayer 2×2 |
| 2 | rawarch ≥ 1.1.0 (every RAW archive, lossless included) | rawarch ≥ 1.1.0 | camera RAW | OpenZL (`raw.zl`, default) or licmt (`raw.lict`) | `anscombe_c1` | Bayer 2×2, X-Trans 6×6 |
| 3 | rawarch ≥ 1.2.0, TIFF sources only | rawarch ≥ 1.2.0 | TIFF | OpenZL (`image.zl`) | none (lossless only) | — |

rawarch 1.2.0 still writes RAW archives as format 2, so rawarch 1.1.x reads them; only TIFF archives are format 3
(section "TIFF sources" below). Every version refuses archives of a newer format
("archivio non riconosciuto o di versione piu' recente") instead of misreading them: rawarch 1.0.x refuses
formats 2 and 3, rawarch 1.1.x refuses format 3. rawarch ≥ 1.1.0 decodes format 1 exactly as 1.0.x did: a missing field always means the 1.0.x
behaviour (`payload.codec` missing = licmt, `payload.layout` missing = `bayer2x2`, `lossy.transform` missing =
`offset_v1` with the stored `o`). Existing archives are never rewritten.

(Unreleased development builds of 1.1.0 wrote a different, OpenZL-only "format 2"; none were kept, and their lossy
archives are refused because they lack `lossy.transform`.)

A `.rawa` file is a ZIP archive (entries stored, not deflated) containing:

| Entry | Required | Content |
|---|---|---|
| `manifest.json` | yes | everything needed to decode and verify (below) |
| `raw.lict` or `raw.zl` | yes | the pixel payload (name in `payload.file`) |
| `metadata.json` | yes | all readable metadata of the original, as JSON (`{"__b64__": ...}` for binary values) |
| `metadata_blobs/*` | no | verbatim metadata blocks: CR3 `CMT1.tiff` … `CMT4.tiff`; RAF `RAF_header.bin` (bytes 0 up to the embedded JPEG), `RAF_CFA_header.bin` (the CFA header block), `EXIF.tiff` (the EXIF of the embedded JPEG) |
| `dng_tags.json` | no | for DNG originals: tags copied into the restored DNG (profile, opcodes, crops…) |
| `LEGGIMI_rawarch.md` | no | copy of the rawarch README, for self-description |

## manifest.json (main fields)

- `format`: `"rawarch"`; `format_version`: `1` | `2`; `mode`: `lossless` | `q025` | `q050`.
- `original`: `name`, `size`, `mtime`, `sha256` of the original file.
- `raw`: `shape` [H, W] of the full sensor array (including masked margins); `visible_top_left_h_w`;
  `cfa_pattern` (n×n indices into `color_desc`, phase relative to the visible origin), `color_desc` (e.g. `RGBG`);
  **format 2:** `cfa_repeat` [n, n] (`[2, 2]` Bayer, `[6, 6]` X-Trans); `black_levels` (per pattern index);
  `white_level`; `color_matrix_xyz_to_cam`; `camera_wb`; `flip`;
  `sha256_pixels_original` and `sha256_pixels_payload` (see below).
- `payload`: `file`; `padded_shape`; `codec` and `codec_version` (version of the licmt or zli program that wrote it);
  **format 2:** `layout` (`bayer2x2` | `phase6x6`) and `shape` (= `raw.shape`). Then, per codec:
  - licmt: `lict_bitstream`, `pgm_maxval`;
  - openzl: `openzl_format_version` (OpenZL frame format, read from the frame header: first 4 bytes little-endian
    minus `0xD7B1A5C0`), `level` (22), `profile` (`le-u16`), `transform` (`phase-planes/row-delta/zigzag`).
- `lossy` (q modes only): `transform` (**format 2, required**: `anscombe_c1`); noise model `g`, `r`; step `k`;
  **format 2:** `min_step` (minimum step in DN, see `anscombe_c1`; rawarch 1.1.0 writes 1; absent means 0); `qmin`; `qsat`; format 1 only: offset `o`; `noise_fit` (diagnostics); `added_error_sigma` (RMS over the visible
  area, in σ); **format 2:** `error_by_band` (below).
- `fallback` (format 2, optional): present when a q mode was requested but the archive was written lossless
  (`mode` is then `lossless` and there is no `lossy` block): `{"requested_mode": "q025" | "q050", "reason": text}`.
  rawarch falls back when the noise model cannot be fitted, or when the worst band (≥ 0.5 % of the pixels) exceeds
  0.11σ for q025 or 0.20σ for q050. Decoders can ignore it.
- `core_exif`, `software` (versions of rawarch, licmt + LICT bitstream or zli, LibRaw, rawpy, numpy), `created`.

**Pixel fingerprint**: SHA-256 over `struct.pack("<II", H, W)` followed by the pixel array as little-endian `uint16`,
row-major. `sha256_pixels_payload` is the fingerprint of the array that decoding must reproduce;
in lossless mode it equals `sha256_pixels_original`.

**`error_by_band`**: for each level band of the original pixel above its black level, `S = raw − b`, in DN:
`<=0`, `1-9`, `10-99`, `100-999`, `1000+` → `{"share": fraction of visible pixels, "rms_sigma": RMS added error in
σ(S) = sqrt(g·max(S, 0) + r)}` (`rms_sigma` null for an empty band). The CLI prints the worst band among those with at
least 0.5 % of the pixels.

## Payload layouts

The payload is the array to store (raw pixels, or quantization indices in lossy modes) of shape `raw.shape` (H, W),
padded at the bottom and right by edge replication to `padded_shape`, a multiple of the layout's cell side n.

| `layout` | n | licmt | OpenZL |
|---|---|---|---|
| `bayer2x2` | 2 | `licmt c -b` (its 2×2 mode; also used for X-Trans, where it compresses best) | 4 planes |
| `phase6x6` | 6 | — | 36 planes (X-Trans) |

OpenZL transform for a layout with cell side n: the n² phase planes `P[dy::n, dx::n]` for dy = 0…n−1, then
dx = 0…n−1, stacked vertically (each (H/n) × (W/n), row-major); row delta `d[r] = p[r] − p[r−1]` (first row minus
zeros) over the whole stack; zigzag `(d << 1) XOR (d >> 15)` on int16. All modulo 2^16. Then
`zli compress -p le-u16 -l 22`.

## Decoding

1. Decode the payload → array `P` of shape `padded_shape` = (Hp, Wp):
   - licmt: `licmt d raw.lict out.pgm`; `P` is the PGM image.
   - openzl: `zli decompress -f raw.zl -o out.u16` gives Hp·Wp little-endian `uint16` values `z`, read as an array of
     shape (n·Hp, Wp/n). Undo the transform, all arithmetic modulo 2^16: zigzag `d = (z >> 1) XOR −(z AND 1)`;
     cumulative sum of `d` along axis 0; split into the n² planes (each Hp/n rows) in the order above.
2. Lossless: result = `P[:H, :W]` with H, W from `raw.shape`.
3. Lossy: for each pixel, with `b` = black level of its CFA position, phase `((y − top) mod n, (x − left) mod n)`
   relative to the visible origin: `q = P + qmin`; if `q == qsat` the pixel is `white_level`; otherwise `T = q·k`,
   `S` from the inverse transform below, value = `clip(round_half_even(S + b), 0, white_level − 1)`; then crop to
   `[:H, :W]`. Everything in IEEE double, in exactly the order written: the result must match the fingerprint.
4. Check the fingerprint against `sha256_pixels_payload`.

### Lossy transforms

Noise model σ(S)² = g·max(S, 0) + r. Encoding: `q = round_half_even(T(S)/k)`; saturated pixels
(`raw ≥ white_level`) get `qsat = max(q of unsaturated) + 1`; stored values are `q − qmin`.

**`anscombe_c1`** (format 2). With `m = min_step` (0 if absent), the knee `(S1, s1)` is:
`s1 = m/k` and `S1 = (s1·s1 − r)/g` if `m > 0` and `k·sqrt(r) < m`; otherwise `s1 = sqrt(r)` and `S1 = 0`.
With `T1 = (2/g)·s1`:

- forward: `T = (2/g)·sqrt(g·S + r)` if `S ≥ S1`, else `T = T1 + (S − S1)/s1`;
- inverse: `S = ((T·g/2)² − r)/g` if `T ≥ T1`, else `S = S1 + (T − T1)·s1`.

The two pieces meet at S1 with the same value and the same slope 1/s1. Above the knee the quantization step is
k·σ(S); below it, a straight line with step k·s1: k·sqrt(r) (k·σ at black) without a minimum, or exactly m DN when
k·sqrt(r) < m. Raw values are integers, so a step below 1 DN can't round anything away and only makes the indices
larger; with `min_step` 1 those pixels are still stored exactly, in fewer bits.

**`offset_v1`** (format 1, decode only). With `o` from the manifest (`max(200, 6·sqrt(r))`):

- forward: `T = (2/g)·sqrt(max(g·(S+o) + r, 0))`;
- inverse: `S = ((T·g/2)² − r)/g − o`.

The offset also enters the noise term, so near black the step is k·sqrt(g·o + r) instead of k·sqrt(r): deep
shadows are quantized several times more coarsely than intended (q050 on a Nikon D3S at ISO 3200: 1.28σ at or below
black, 0.74σ at 1–9 DN, against a 0.14–0.19σ target). Fixed by `anscombe_c1`; old archives keep decoding as written.

**OpenZL stability.** The `zli` program states that no version stability is implied. rawarch records the zli version
and the frame format version in every archive, and verifies each archive right after writing it. Before upgrading
zli, run `rawarch verify` on a few existing OpenZL archives with the new version; keep the old `zli` next to the
archives if it cannot read them.

## Restored DNG

Visible area only, 16-bit uncompressed. `CFARepeatPatternDim` [n, n] and an n²-byte `CFAPattern` (0 = R, 1 = G,
2 = B) from the visible origin. `BlackLevelRepeatDim` [2, 2] with 4 values for Bayer; for X-Trans [1, 1] with one value
when all channels are equal, else [6, 6] with 36. Colour matrix (D65) and `AsShotNeutral` from LibRaw, EXIF basics,
the whole manifest and metadata in `DNGPrivateData`, and for DNG originals the tags in `dng_tags.json`.

## TIFF sources (format 3)

Scans, developed exports and astronomical stacks. Lossless only: the q modes rely on the noise model of a linear
raw sensor. A q mode requested for a TIFF is recorded as `fallback` (`mode` is `lossless`), and the payload is always
OpenZL, whatever `--codec` says.

**Accepted:** one image per file (a single IFD, no SubIFDs), grey (`PhotometricInterpretation` 0 or 1, one sample) or
RGB (2, three samples; JPEG-compressed YCbCr is decoded and stored as RGB), 8, 16, 32 or 64 bits per sample as
unsigned or signed integers or IEEE floats, any compression tifffile and imagecodecs can decode, strips or tiles,
chunky or planar, either byte order, classic TIFF or BigTIFF. **Refused** with an error: more than one IFD (pages,
reduced-resolution images), SubIFDs (330), Photoshop layers (`ImageSourceData`, 37724), `ExtraSamples` (338: alpha,
masks), palette, CMYK, Lab and other colour models, other bit depths. The checks on 330, 37724 and 338 read the IFD
directly, not through tifffile, which drops tags it cannot parse.

Entries: `manifest.json`, `metadata.json` (as for RAW: every tag tifffile reads, as JSON), `tiff_tags.json`, the
payload `image.zl`, `LEGGIMI_rawarch.md`. No `metadata_blobs/`.

**manifest.json:** `format_version` 3, `source`: `"tiff"`, `mode`: `"lossless"`, `original` (as for RAW), `image`:
`shape` [H, W, C], `dtype` (numpy `dtype.str` of a sample, little-endian: `|u1`, `<u2`, `<i2`, `<u4`, `<f4`, `<f8`...),
`photometric` (written to the restored file), `sha256_pixels`; `payload`: `file` (`image.zl`), `codec` (`openzl`),
`codec_version`, `openzl_format_version`, `level` (22), `profile` (`u8`, `le-u16`, `le-u32` or `le-u64`: one sample
per element), `layout` (`planes`), `shape` [H, W, C], `dtype` (as in `image`), `transform`
(`planes/row-delta/zigzag`, or `planes/float-order/row-delta/zigzag` for floats); `fallback` (optional); `core_exif`;
`software` (rawarch, tifffile, numpy, zli); `created`.

**Pixel fingerprint (`sha256_pixels`):** SHA-256 over `struct.pack("<III", H, W, C)`, then `dtype` as ASCII followed by
one zero byte, then the samples little-endian in row, column, channel order. Floats are compared bit for bit (NaN
payloads, −0).

**Payload transform**, with n = bytes per sample and all integer arithmetic modulo 2^(8n): the C planes (H × W) stacked
vertically, channel 0 first, each sample read as an n-byte unsigned integer; for floats, `float_order` first: with s
the same bits as a signed integer, `s XOR ((s >> (8n − 1)) AND (2^(8n−1) − 1))` (arithmetic shift), which orders the
integers like the floats and is its own inverse. Then row delta over the whole stack (first row minus zeros), zigzag
`(d << 1) XOR (d >> (8n − 1))` on the signed value, and `zli compress -p <profile> -l 22`.

**Decoding:** `zli decompress` gives H·W·C little-endian n-byte values, read as an array (C·H, W); zigzag inverse
`(z >> 1) XOR −(z AND 1)`, cumulative sum along axis 0, `float_order` again for floats, reinterpret as `dtype`, split
into the C planes and interleave to (H, W, C). Check the fingerprint.

**`tiff_tags.json`:** the tags of the image IFD to restore, byte for byte, in the byte order of the original:
`{"byteorder": "<" | ">", "tags": [{"code", "type", "count", "b64"}], "sub": {"34665": node, "34853": node}}`,
where `b64` is the base64 of the value bytes as stored in the file and each node has the same `tags` and `sub` (the
EXIF node can hold `"40965"`, the Interoperability IFD). Left out of the image IFD: the structure tags, which the
writer recomputes (256–259, 262, 266, 273, 277–279, 284, 317, 322–325, 338, 339, 347, 513, 514, 529–532), and tags of
unknown type. Everything else is kept as is: ICC profile (34675), XMP (700), IPTC (33723), Photoshop resources (34377),
resolution, orientation, descriptions. Values holding absolute file offsets (a MakerNote that uses them, for
example) are copied as bytes and may no longer point to the right place; `metadata.json` keeps their decoded form.

### Restored TIFF

Same name as the original. Uncompressed, chunky (`PlanarConfiguration` 1), strips of about 1 MB, in the byte order of
the original; classic TIFF unless the file would exceed 4 GB or a tag uses a 64-bit type (then BigTIFF). Image IFD:
the structure tags (`ImageWidth`, `ImageLength`, `BitsPerSample`, `Compression` 1, `PhotometricInterpretation` from the
manifest, `StripOffsets`, `SamplesPerPixel`, `RowsPerStrip`, `StripByteCounts`, `PlanarConfiguration`,
`SampleFormat`), plus every tag of `tiff_tags.json`; the EXIF, GPS and Interoperability IFDs are written with their
pointers updated. The file is not the original byte for byte (compression, tiling and layout change), but pixels and
tags are the same.

## Thumbnail sidecar (optional, not part of the archive)

`NAME.rawa.jpg` next to `NAME.rawa` (with `--thumbs`): JPEG, long edge 1024 px, built from the preview embedded in the
RAW (or a half-size development when there is none), or for a TIFF from its pixels (unsigned integers over their
full range, floats and signed integers between the 0.05th and 99.95th percentile, dark linear data with a median
below 10 % stretched so that the median lands at 25 %), already rotated. EXIF: Make, Model, DateTimeOriginal, LensModel,
Artist, Copyright, and ImageDescription `rawarch: NAME.rawa sha256=<sha256 of the original>`. Its modification time
is the original's. Deleting it loses nothing.
