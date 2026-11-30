# rawarch archive format, versions 1 and 2 (`.rawa`)

The two versions differ only in the pixel codec:

| `format_version` | Payload codec | Entry | Written by | Readable by |
|---|---|---|---|---|
| 1 | licmt (LICT bitstream) | `raw.lict` | every rawarch version with `--codec licmt` (the CLI default) | rawarch ≥ 1.0.0 |
| 2 | OpenZL (`zli`) | `raw.zl` | rawarch ≥ 1.1.0 with `--codec openzl` (the GUI default) | rawarch ≥ 1.1.0 |

rawarch 1.0.x refuses format 2 archives with a clear message instead of misreading them. Readers decide what to run
from `payload.codec` (missing = `licmt`, as in archives written by 1.0.x).

A `.rawa` file is a ZIP archive (entries stored, not deflated) containing:

| Entry | Required | Content |
|---|---|---|
| `manifest.json` | yes | everything needed to decode and verify (below) |
| `raw.lict` or `raw.zl` | yes | the pixel payload (name in `payload.file`) |
| `metadata.json` | yes | all readable metadata of the original, as JSON (`{"__b64__": ...}` for binary values) |
| `metadata_blobs/*` | no | verbatim metadata blocks (CR3: `CMT1.tiff` … `CMT4.tiff`) |
| `dng_tags.json` | no | for DNG originals: tags copied into the restored DNG (profile, opcodes, crops…) |
| `LEGGIMI_rawarch.md` | no | copy of the rawarch README, for self-description |

## manifest.json (main fields)

- `format`: `"rawarch"`; `format_version`: `1` | `2`; `mode`: `lossless` | `q025` | `q050`.
- `original`: `name`, `size`, `mtime`, `sha256` of the original file.
- `raw`: `shape` [H, W] of the full sensor array (including masked margins); `visible_top_left_h_w`;
  `cfa_pattern` (2×2 indices into `color_desc`), `color_desc` (e.g. `RGBG`); `black_levels` (per pattern index);
  `white_level`; `color_matrix_xyz_to_cam`; `camera_wb`; `flip`;
  `sha256_pixels_original` and `sha256_pixels_payload` (see below).
- `payload`: `file`; `padded_shape` (array padded to even size by edge replication); `codec` and `codec_version`
  (version of the licmt or zli program that wrote it). Then, per codec:
  - licmt: `lict_bitstream`, `pgm_maxval`;
  - openzl: `openzl_format_version` (OpenZL frame format, read from the frame header: first 4 bytes little-endian
    minus `0xD7B1A5C0`), `level` (22), `profile` (`le-u16`), `transform` (`cfa-planes/row-delta/zigzag`).
- `lossy` (q modes only): noise model `g`, `r`; step `k`; offset `o`; `qmin`; `qsat`; fit diagnostics; `added_error_sigma`.
- `core_exif`, `software` (versions of rawarch, licmt + LICT bitstream or zli, LibRaw, rawpy, numpy), `created`.

**Pixel fingerprint**: SHA-256 over `struct.pack("<II", H, W)` followed by the pixel array as little-endian `uint16`,
row-major. `sha256_pixels_payload` is the fingerprint of the array that decoding must reproduce;
in lossless mode it equals `sha256_pixels_original`.

## Decoding

1. Decode the payload → array `P` of shape `padded_shape` = (H, W), both even:
   - licmt: `licmt d raw.lict out.pgm`; `P` is the PGM image.
   - openzl: `zli decompress -f raw.zl -o out.u16` gives H·W little-endian `uint16` values `z`, read as an array of
     shape (2H, W/2). Undo the transform, all arithmetic modulo 2^16:
     1. zigzag: `d = (z >> 1) XOR −(z AND 1)`;
     2. row delta: `p` = cumulative sum of `d` along the rows (axis 0), starting from a row of zeros;
     3. CFA planes: `p` is the four planes `P[0::2, 0::2]`, `P[0::2, 1::2]`, `P[1::2, 0::2]`, `P[1::2, 1::2]`
        stacked vertically, each H/2 rows high.
2. Lossless: result = `P[:H, :W]` with H, W from `raw.shape`.
3. Lossy: for each pixel, with `b` = black level of its CFA position (pattern phase relative to the visible origin):
   `q = P + qmin`; if `q == qsat` the pixel is `white_level`; otherwise
   `T = q·k`, `S = ((T·g/2)² − r)/g − o`, value = `clip(round_half_even(S + b), 0, white_level − 1)`,
   computed in IEEE double in exactly this order. Then crop to `[:H, :W]`.
4. Check the fingerprint against `sha256_pixels_payload`.

Encoding (for reference): `T = (2/g)·sqrt(max(g·(S+o)+r, 0))` with `S = raw − b`, `q = round_half_even(T/k)`;
saturated pixels (`raw ≥ white_level`) get `qsat = max(q of unsaturated) + 1`; stored values are `q − qmin`.
OpenZL: `zli compress -p le-u16 -l 22` on the transformed array (CFA planes, `d[r] = p[r] − p[r−1]`, zigzag
`(d << 1) XOR (d >> 15)` on int16).

**OpenZL stability.** The `zli` program states that no version stability is implied. rawarch records the zli version
and the frame format version in every archive, and verifies each archive right after writing it. Before upgrading
zli, run `rawarch verify` on a few existing format 2 archives with the new version; keep the old `zli` next to the
archives if it cannot read them.

## Thumbnail sidecar (optional, not part of the archive)

`NAME.rawa.jpg` next to `NAME.rawa` (with `--thumbs`): JPEG, long edge 1024 px, built from the preview embedded in the
RAW (or a half-size development when there is none), already rotated. EXIF: Make, Model, DateTimeOriginal, LensModel,
Artist, Copyright, and ImageDescription `rawarch: NAME.rawa sha256=<sha256 of the original>`. Its modification time
is the original's. Deleting it loses nothing.
