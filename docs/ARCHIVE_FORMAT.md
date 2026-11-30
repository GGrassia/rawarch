# rawarch archive format, version 1 (`.rawa`)

A `.rawa` file is a ZIP archive (entries stored, not deflated) containing:

| Entry | Required | Content |
|---|---|---|
| `manifest.json` | yes | everything needed to decode and verify (below) |
| `raw.lict` | yes | the pixel payload, a licmt LICT stream (Bayer mode) |
| `metadata.json` | yes | all readable metadata of the original, as JSON (`{"__b64__": ...}` for binary values) |
| `metadata_blobs/*` | no | verbatim metadata blocks (CR3: `CMT1.tiff` … `CMT4.tiff`) |
| `dng_tags.json` | no | for DNG originals: tags copied into the restored DNG (profile, opcodes, crops…) |
| `LEGGIMI_rawarch.md` | no | copy of the rawarch README, for self-description |

## manifest.json (main fields)

- `format`: `"rawarch"`; `format_version`: `1`; `mode`: `lossless` | `q025` | `q050`.
- `original`: `name`, `size`, `mtime`, `sha256` of the original file.
- `raw`: `shape` [H, W] of the full sensor array (including masked margins); `visible_top_left_h_w`;
  `cfa_pattern` (2×2 indices into `color_desc`), `color_desc` (e.g. `RGBG`); `black_levels` (per pattern index);
  `white_level`; `color_matrix_xyz_to_cam`; `camera_wb`; `flip`;
  `sha256_pixels_original` and `sha256_pixels_payload` (see below).
- `payload`: `file` (`raw.lict`), `pgm_maxval`, `padded_shape` (array padded to even size by edge replication).
- `lossy` (q modes only): noise model `g`, `r`; step `k`; offset `o`; `qmin`; `qsat`; fit diagnostics; `added_error_sigma`.
- `core_exif`, `software` (versions of rawarch, licmt, LICT bitstream, LibRaw, rawpy, numpy), `created`.

**Pixel fingerprint**: SHA-256 over `struct.pack("<II", H, W)` followed by the pixel array as little-endian `uint16`,
row-major. `sha256_pixels_payload` is the fingerprint of the array that decoding must reproduce;
in lossless mode it equals `sha256_pixels_original`.

## Decoding

1. Decode `raw.lict` with licmt → array `P` of shape `padded_shape`.
2. Lossless: result = `P[:H, :W]`.
3. Lossy: for each pixel, with `b` = black level of its CFA position (pattern phase relative to the visible origin):
   `q = P + qmin`; if `q == qsat` the pixel is `white_level`; otherwise
   `T = q·k`, `S = ((T·g/2)² − r)/g − o`, value = `clip(round_half_even(S + b), 0, white_level − 1)`,
   computed in IEEE double in exactly this order. Then crop to `[:H, :W]`.
4. Check the fingerprint against `sha256_pixels_payload`.

Encoding (for reference): `T = (2/g)·sqrt(max(g·(S+o)+r, 0))` with `S = raw − b`, `q = round_half_even(T/k)`;
saturated pixels (`raw ≥ white_level`) get `qsat = max(q of unsaturated) + 1`; stored values are `q − qmin`.
