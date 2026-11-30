#!/usr/bin/env python3
"""
rawarch - archiviazione compatta di file RAW (CR3, ARW, ...) con ripristino in DNG.

  rawarch.py archive FILE_O_CARTELLE... -o CARTELLA_ARCHIVIO [--mode lossless|q025|q050]
  rawarch.py restore ARCHIVI_O_CARTELLE... -o CARTELLA_DNG
  rawarch.py verify  ARCHIVI_O_CARTELLE...
  rawarch.py info    ARCHIVIO

Vedi README.md per uso, limiti e avvertenze.
"""
import argparse, base64, datetime, hashlib, io, json, logging, os, shutil, struct, subprocess, sys, tempfile, zipfile

import numpy as np

FORMAT = "rawarch"
FORMAT_VERSION = 1
__version__ = "1.0.2"
LICT_SUPPORTED = {1}
MODES = {"lossless": None, "q025": 0.25, "q050": 0.5}
RAW_EXT = {".cr3", ".cr2", ".arw", ".nef", ".raf", ".orf", ".rw2", ".pef", ".dng", ".srw"}
logging.getLogger("tifffile").disabled = True


# ---------------------------------------------------------------- utilita'
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def sha256_array(a):
    a = np.ascontiguousarray(a, dtype="<u2")
    h = hashlib.sha256()
    h.update(struct.pack("<II", *a.shape))
    h.update(a.tobytes())
    return h.hexdigest()


def find_licmt():
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.environ.get("RAWARCH_LICMT")]
    for base in (os.path.join(here, "licmt"), os.path.join(here, "..", "licmt", "licmt")):   # accanto / progetto affiancato
        cands += [base + ".exe", base] if os.name == "nt" else [base, base + ".exe"]
    cands.append(shutil.which("licmt"))                       # su Windows which() trova anche licmt.exe
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return os.path.abspath(c)
    sys.exit("ERRORE: eseguibile 'licmt' non trovato. Compila il progetto licmt ('make' in ../licmt), "
             "mettilo nel PATH oppure indica il percorso con la variabile RAWARCH_LICMT.")


_LICMT_INFO = None


def licmt_info():
    """Versione di licmt e del bitstream; rifiuta versioni di bitstream non supportate."""
    global _LICMT_INFO
    if _LICMT_INFO is None:
        exe = find_licmt()
        r = subprocess.run([exe, "--version"], capture_output=True, text=True)
        import re
        m = re.match(r"licmt (\S+) \(bitstream LICT (\d+)\)", r.stdout.strip())
        if r.returncode != 0 or not m:
            sys.exit(f"ERRORE: {exe} non risponde a --version: serve licmt >= 1.0.0")
        if int(m.group(2)) not in LICT_SUPPORTED:
            sys.exit(f"ERRORE: licmt usa il bitstream LICT {m.group(2)}, rawarch {__version__} supporta {sorted(LICT_SUPPORTED)}")
        _LICMT_INFO = {"path": exe, "version": m.group(1), "bitstream": int(m.group(2))}
    return _LICMT_INFO


def run_licmt(args):
    r = subprocess.run([licmt_info()["path"]] + args, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("licmt fallito: " + r.stderr.strip())
    return r.stderr.strip()


def write_pgm(path, a, maxval):
    h, w = a.shape
    with open(path, "wb") as f:
        f.write(f"P5\n{w} {h}\n{maxval}\n".encode())
        f.write(np.ascontiguousarray(a, dtype=">u2" if maxval > 255 else "u1").tobytes())


def read_pgm(path):
    with open(path, "rb") as f:
        data = f.read()
    parts, pos = [], 0
    while len(parts) < 4:
        while data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b"#":
            while data[pos:pos + 1] not in (b"\n", b""):
                pos += 1
            continue
        start = pos
        while not data[pos:pos + 1].isspace():
            pos += 1
        parts.append(data[start:pos])
    pos += 1
    w, h, maxval = int(parts[1]), int(parts[2]), int(parts[3])
    dt = ">u2" if maxval > 255 else "u1"
    return np.frombuffer(data[pos:], dtype=dt, count=w * h).reshape(h, w).astype(np.uint16)


def jsonable(v, limit=1 << 20):
    if isinstance(v, bytes):
        if len(v) > limit:
            return {"__omesso__": f"{len(v)} byte"}
        return {"__b64__": base64.b64encode(v).decode()}
    if isinstance(v, dict):
        return {str(k): jsonable(x, limit) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x, limit) for x in v]
    if isinstance(v, np.ndarray):
        return jsonable(v.tolist(), limit)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    if hasattr(v, "name") and hasattr(v, "value"):   # enum
        return int(v.value) if isinstance(v.value, int) else str(v.name)
    if isinstance(v, (int, float, str)) or v is None:
        return v
    return str(v)


# ------------------------------------------------------------- metadati
def iso_boxes(data, start, end, want, found):
    o = start
    while o + 8 <= end:
        size, typ = struct.unpack(">I4s", data[o:o + 8])
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", data[o + 8:o + 16])[0]; hdr = 16
        elif size == 0:
            size = end - o
        if size < hdr:
            break
        t = typ.decode("latin1")
        if t in want:
            found.setdefault(t, data[o + hdr:o + size])
        if t in ("moov", "trak") or (t == "uuid" and data[o + 8:o + 24].hex().startswith("85c0b687")):
            inner = o + hdr + (16 if t == "uuid" else 0)
            iso_boxes(data, inner, o + size, want, found)
        o += size


def tiff_tags(blob):
    import tifffile
    out = {}
    try:
        tf = tifffile.TiffFile(io.BytesIO(blob))
        for tag in tf.pages[0].tags:
            out[tag.name] = tag.value
    except Exception as e:
        out["__errore__"] = str(e)
    return out


def extract_metadata(path):
    """Ritorna (metadati_json, blob_verbatim{nome: bytes}, core_exif)."""
    with open(path, "rb") as f:
        head = f.read(64)
    meta, blobs = {}, {}
    if head[4:8] == b"ftyp" and b"crx" in head[8:16]:          # Canon CR3
        data = open(path, "rb").read()
        found = {}
        iso_boxes(data, 0, len(data), {"CMT1", "CMT2", "CMT3", "CMT4"}, found)
        names = {"CMT1": "IFD0", "CMT2": "EXIF", "CMT3": "MakerNotes_Canon", "CMT4": "GPS"}
        for k, blob in found.items():
            blobs[k + ".tiff"] = blob
            meta[names[k]] = tiff_tags(blob)
        flat = {}
        for sect in ("IFD0", "EXIF", "GPS"):
            flat.update({k: v for k, v in meta.get(sect, {}).items()})
    else:                                                        # formati basati su TIFF
        import tifffile
        flat = {}
        try:
            with tifffile.TiffFile(path) as tf:
                for i, page in enumerate(tf.pages):
                    d = {}
                    for tag in page.tags:
                        if tag.name in ("StripOffsets", "StripByteCounts", "TileOffsets", "TileByteCounts",
                                        "JPEGInterchangeFormat", "JPEGInterchangeFormatLength"):
                            continue
                        d[tag.name] = tag.value
                    meta[f"IFD{i}"] = d
                    if i == 0:
                        flat.update(d)
                        if isinstance(d.get("ExifTag"), dict):
                            flat.update(d["ExifTag"])
                        if isinstance(d.get("GPSTag"), dict):
                            flat["GPS"] = d["GPSTag"]
        except Exception as e:
            meta["__errore__"] = str(e)
    core = {}
    for key, names in {"Make": ["Make"], "Model": ["Model"], "ExposureTime": ["ExposureTime"],
                       "FNumber": ["FNumber"], "ISO": ["ISOSpeedRatings", "PhotographicSensitivity", "ISO"],
                       "DateTimeOriginal": ["DateTimeOriginal"], "FocalLength": ["FocalLength"],
                       "LensModel": ["LensModel"], "BodySerialNumber": ["BodySerialNumber"],
                       "SubsecTimeOriginal": ["SubsecTimeOriginal", "SubSecTimeOriginal"],
                       "ExposureBiasValue": ["ExposureBiasValue"], "Artist": ["Artist"], "Copyright": ["Copyright"]}.items():
        for n in names:
            if n in flat and flat[n] not in (None, "", b""):
                core[key] = flat[n]; break
    return jsonable(meta), blobs, jsonable(core)


# ------------------------------------------- passthrough dei tag DNG
# Tag dell'IFD principale da copiare nel DNG ripristinato: profilo colore, esposizione di base, rumore, identita'.
DNG_MAIN_CODES = {50706, 50707, 50708, 50709, 50721, 50722, 50723, 50724, 50725, 50726, 50727, 50728, 50729,
                  50730, 50731, 50732, 50734, 50735, 50736, 50778, 50779, 50781, 50931, 50932, 50934, 50936,
                  50937, 50938, 50939, 50940, 50941, 50942, 50964, 50965, 50981, 50982, 51041, 51107, 51108,
                  51109, 51110, 51111, 51112, 52525, 52526, 52527, 52529, 52530, 52531, 52532, 52533, 52534,
                  52535, 52536, 52537, 52538, 52543, 52544, 52545, 52546, 52547, 52548, 52550, 52551, 52552}
# Tag dell'IFD del raw legati alla geometria (copiati solo se l'area utile coincide con quella ripristinata).
DNG_RAW_GEOM_CODES = {50718, 50719, 50720, 50733, 50737, 50738, 50780, 51008, 51009, 51022, 51125}


def _enc_tag(tag, ifd):
    v = tag.value
    dt = int(tag.dtype)
    if isinstance(v, (bytes, bytearray)):
        val = {"b64": base64.b64encode(bytes(v)).decode()}
    elif isinstance(v, str):
        val = v
    elif isinstance(v, np.ndarray):
        val = v.ravel().tolist()
    elif isinstance(v, (tuple, list)):
        val = [x.value if hasattr(x, "value") else x for x in v]
    else:
        val = [v.value if hasattr(v, "value") else v]
    return {"ifd": ifd, "name": tag.name, "code": int(tag.code), "dtype": dt, "count": int(tag.count), "value": jsonable(val, 1 << 24)}


def extract_dng_tags(path):
    """Se il file e' un DNG, ritorna i tag da riportare nel DNG ripristinato (o None)."""
    import tifffile
    try:
        with tifffile.TiffFile(path) as tf:
            p0 = tf.pages[0]
            if 50706 not in p0.tags:
                return None
            cands = [p0] + list(p0.pages or [])
            rawifd = next((p for p in cands if p.tags.get("PhotometricInterpretation") is not None
                           and int(p.tags["PhotometricInterpretation"].value) == 32803), None)
            if rawifd is None:
                return None
            out = [_enc_tag(t, "main") for t in p0.tags if int(t.code) in DNG_MAIN_CODES]
            out += [_enc_tag(t, "raw") for t in rawifd.tags if int(t.code) in DNG_RAW_GEOM_CODES]
            h = int(rawifd.tags["ImageLength"].value); w = int(rawifd.tags["ImageWidth"].value)
            aa = list(rawifd.tags["ActiveArea"].value) if "ActiveArea" in rawifd.tags else [0, 0, h, w]
            return {"tags": out, "active_area_top_left_bottom_right": [int(x) for x in aa]}
    except Exception:
        return None


def apply_dng_tags(t, info, vis):
    """Sovrascrive/aggiunge nel DNGTags di pidng i tag originali; ritorna un elenco di avvisi."""
    from pidng.dng import Type
    types = {1: Type.Byte, 2: Type.Ascii, 3: Type.Short, 4: Type.Long, 5: Type.Rational, 6: Type.Sbyte,
             7: Type.Undefined, 8: Type.Sshort, 9: Type.Slong, 10: Type.Srational, 11: Type.Float, 12: Type.Double}
    warns = []
    vt, vl, vh, vw = vis
    a = info.get("active_area_top_left_bottom_right")
    geom_ok = a is not None and [vt, vl, vt + vh, vl + vw] == a
    if not geom_ok and any(e["ifd"] == "raw" for e in info.get("tags", [])):
        warns.append("area utile diversa dall'originale: correzioni obiettivo e ritagli DNG non riportati")
    for e in info.get("tags", []):
        if e["ifd"] == "raw" and not geom_ok:
            continue
        typ = types.get(e["dtype"])
        if typ is None:
            continue
        v = e["value"]
        try:
            if isinstance(v, dict) and "b64" in v:
                v = list(base64.b64decode(v["b64"]))
            if typ in (Type.Rational, Type.Srational):
                v = [[int(v[i]), int(v[i + 1])] for i in range(0, len(v), 2)]
            elif typ == Type.Ascii:
                sv = v if isinstance(v, str) else bytes(v).decode("latin1")
                sv = sv.rstrip("\x00")
                try:
                    sv.encode("ascii")
                except UnicodeEncodeError:
                    typ, v = Type.Byte, list(sv.encode("utf-8")) + [0]
                else:
                    v = sv
            elif typ in (Type.Float, Type.Double):
                v = [float(x) for x in v]
            elif not isinstance(v, list):
                v = [int(v)]
            else:
                v = [int(x) for x in v]
            if e["code"] in (50706, 50707):
                continue                           # DNGVersion li scrive pidng (1.4 / 1.0)
            store = getattr(t, "__tags__")
            for k in [k for k in list(store) if k[0] == e["code"]]:
                del store[k]                       # un solo tag per codice: vince l'originale
            t.set((e["code"], typ), v)
        except Exception as ex:
            warns.append(f"tag {e['name']} non riportato: {ex}")
    return warns


# ---------------------------------------------------- modello di rumore
def fit_noise(vis, pattern, desc, black):
    """Stima sigma^2 = g*S + r dai due verdi del mosaico (differenze G1-G2 in blocchi piatti)."""
    h, w = vis.shape[0] // 2 * 2, vis.shape[1] // 2 * 2
    v = vis[:h, :w].astype(np.float64)
    gpos = [(i, j) for i in range(2) for j in range(2) if chr(desc[pattern[i][j]]) == "G"]
    if len(gpos) != 2:
        raise ValueError("schema CFA senza due verdi: modalita' lossy non supportata")
    (a, b), (c, d) = gpos
    g1, g2 = v[a::2, b::2], v[c::2, d::2]
    bg = (black[pattern[a][b]] + black[pattern[c][d]]) / 2
    B = 8
    H, W = (g1.shape[0] // B) * B, (g1.shape[1] // B) * B
    blk = lambda x: x[:H, :W].reshape(H // B, B, W // B, B).transpose(0, 2, 1, 3).reshape(-1, B * B)
    dvar = blk(g1 - g2).var(1) / 2
    m = blk((g1 + g2) / 2 - bg).mean(1)
    hi = np.percentile(m, 99.5)
    edges = np.unique(np.concatenate([np.linspace(-20, 60, 5), np.geomspace(60, max(hi, 120), 16)]))
    corr = 1 - 1.645 * np.sqrt(2 / (B * B - 1))
    xs, ys = [], []
    for lo, up in zip(edges[:-1], edges[1:]):
        s = (m >= lo) & (m < up)
        if s.sum() >= 100:
            xs.append(m[s].mean()); ys.append(np.percentile(dvar[s], 5) / corr)
    if len(xs) < 4:
        raise ValueError("troppo pochi blocchi uniformi per stimare il rumore")
    xs, ys = np.array(xs), np.array(ys)
    A = np.vstack([np.clip(xs, 0, None), np.ones_like(xs)]).T
    wgt = 1 / np.maximum(ys, 1e-3)
    gain, read = np.linalg.lstsq(A * wgt[:, None], ys * wgt, rcond=None)[0]
    if not (gain > 0):
        raise ValueError(f"stima del rumore non plausibile (g={gain:.4f})")
    read = max(float(read), 1.0)
    return float(gain), read, {"livelli": [round(float(x), 1) for x in xs],
                               "sigma_misurata": [round(float(np.sqrt(y)), 2) for y in ys]}


CHUNK = 256   # righe elaborate per volta: limita la RAM sui file molto grandi


def black_map(shape, top, left, pattern, black, r0=0, r1=None):
    r1 = shape[0] if r1 is None else r1
    yy = (np.arange(r0, r1) - top) % 2
    xx = (np.arange(shape[1]) - left) % 2
    pat = np.array(pattern)[yy[:, None], xx[None, :]]
    return np.array(black, dtype=np.float64)[pat]


def lossy_forward(raw, top, left, pattern, black, white, g, r, k):
    o = max(200.0, 6 * np.sqrt(r))
    q = np.empty(raw.shape, dtype=np.int32)
    for r0 in range(0, raw.shape[0], CHUNK):
        r1 = min(r0 + CHUNK, raw.shape[0])
        S = raw[r0:r1].astype(np.float64) - black_map(raw.shape, top, left, pattern, black, r0, r1)
        T = (2 / g) * np.sqrt(np.clip(g * (S + o) + r, 0, None))
        q[r0:r1] = np.round(T / k)
    sat = raw >= white
    qmin = int(q.min())
    qsat = int(q[~sat].max()) + 1 if (~sat).any() else int(q.max()) + 1
    q[sat] = qsat
    q -= qmin
    if q.max() > 65535:
        raise ValueError("indici di quantizzazione fuori scala")
    return q.astype(np.uint16), {"g": g, "r": r, "k": k, "o": o, "qmin": qmin, "qsat": qsat}


def lossy_inverse(idx, top, left, pattern, black, white, p):
    out = np.empty(idx.shape, dtype=np.uint16)
    for r0 in range(0, idx.shape[0], CHUNK):
        r1 = min(r0 + CHUNK, idx.shape[0])
        q = idx[r0:r1].astype(np.int64) + p["qmin"]
        T = q.astype(np.float64) * p["k"]
        Sb = ((T * p["g"] / 2) ** 2 - p["r"]) / p["g"] - p["o"]
        o = np.clip(np.round(Sb + black_map(idx.shape, top, left, pattern, black, r0, r1)), 0, white - 1)
        o[q == p["qsat"]] = white
        out[r0:r1] = o
    return out


def added_error(raw, final, top, left, pattern, black, g, r):
    acc, n = 0.0, 0
    for r0 in range(0, raw.shape[0], CHUNK):
        r1 = min(r0 + CHUNK, raw.shape[0])
        a = raw[r0:r1].astype(np.float64)
        sig = np.sqrt(g * np.clip(a - black_map(raw.shape, top, left, pattern, black, r0, r1), 0, None) + r)
        acc += float((((final[r0:r1].astype(np.float64) - a) / sig) ** 2).sum()); n += a.size
    return float(np.sqrt(acc / n))


# ------------------------------------------------------------- archive
def archive_one(path, outdir, mode, jobs, verify=True):
    import rawpy
    t0 = datetime.datetime.now()
    st = os.stat(path)
    meta, blobs, core = extract_metadata(path)
    with rawpy.imread(path) as rp:
        raw = rp.raw_image.copy()
        s = rp.sizes
        pattern = rp.raw_pattern.tolist() if rp.raw_pattern is not None else None
        desc = list(rp.color_desc)
        black = [int(b) for b in rp.black_level_per_channel]
        white = int(rp.white_level)
        cmat = np.array(rp.rgb_xyz_matrix[:3], dtype=np.float64).tolist()
        wb = [float(x) for x in rp.camera_whitebalance]
        flip = int(s.flip)
        libraw = ".".join(map(str, rawpy.libraw_version))
    if pattern is None or np.array(pattern).shape != (2, 2) or len(set(chr(desc[p]) for row in pattern for p in row)) != 3:
        raise ValueError("solo sensori Bayer 2x2 RGB sono supportati (niente X-Trans, Foveon, monocromatici)")
    if raw.ndim != 2:
        raise ValueError("raw non a singolo piano (es. pixel-shift o sRAW): non supportato")
    vis = (int(s.top_margin), int(s.left_margin), int(s.height), int(s.width))
    H0, W0 = raw.shape
    padded = np.pad(raw, ((0, H0 & 1), (0, W0 & 1)), mode="edge") if (H0 | W0) & 1 else raw
    manifest = {
        "format": FORMAT, "format_version": FORMAT_VERSION, "mode": mode,
        "original": {"name": os.path.basename(path), "size": st.st_size, "mtime": st.st_mtime,
                     "sha256": sha256_file(path)},
        "raw": {"shape": [H0, W0], "visible_top_left_h_w": list(vis), "cfa_pattern": pattern,
                "color_desc": "".join(chr(c) for c in desc), "black_levels": black, "white_level": white,
                "color_matrix_xyz_to_cam": cmat, "camera_wb": wb, "flip": flip,
                "sha256_pixels_original": sha256_array(raw)},
        "core_exif": core,
        "software": {"rawarch": __version__, "licmt": licmt_info()["version"],
                     "lict_bitstream": licmt_info()["bitstream"], "libraw": libraw,
                     "rawpy": __import__("rawpy").__version__, "numpy": np.__version__,
                     "rawarch_format": FORMAT_VERSION},
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    with tempfile.TemporaryDirectory() as td:
        pgm, lict, back = (os.path.join(td, n) for n in ("a.pgm", "a.lict", "b.pgm"))
        if mode == "lossless":
            payload, maxval = padded, max(int(padded.max()), 255)
            final = raw
        else:
            vt, vl, vh, vw = vis
            gain, read, diag = fit_noise(raw[vt:vt + vh, vl:vl + vw], pattern, desc, black)
            payload, params = lossy_forward(padded, vt, vl, pattern, black, white, gain, read, MODES[mode])
            maxval = max(int(payload.max()), 255)
            final = lossy_inverse(payload, vt, vl, pattern, black, white, params)[:H0, :W0]
            # errore misurato solo sull'area visibile: margini mascherati e padding (es. Sony) non sono immagine
            err = added_error(raw[vt:vt + vh, vl:vl + vw], final[vt:vt + vh, vl:vl + vw], 0, 0, pattern, black, gain, read)
            manifest["lossy"] = dict(params, noise_fit=diag, added_error_sigma=round(err, 4))
        manifest["raw"]["sha256_pixels_payload"] = sha256_array(final)
        write_pgm(pgm, payload, maxval)
        run_licmt(["c", "-b", "-j", str(jobs), pgm, lict])
        manifest["payload"] = {"file": "raw.lict", "pgm_maxval": maxval, "padded_shape": list(padded.shape)}
        os.makedirs(outdir, exist_ok=True)
        out = os.path.join(outdir, os.path.splitext(os.path.basename(path))[0] + ".rawa")
        tmp = out + ".partial"
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
            z.writestr("manifest.json", json.dumps(manifest, indent=1, ensure_ascii=False))
            z.writestr("metadata.json", json.dumps(meta, indent=1, ensure_ascii=False))
            for n, b in blobs.items():
                z.writestr("metadata_blobs/" + n, b)
            dngt = extract_dng_tags(path)
            if dngt is not None:
                z.writestr("dng_tags.json", json.dumps(dngt, ensure_ascii=False))
            z.write(lict, "raw.lict")
            src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "README.md")
            if os.path.exists(src):
                z.write(src, "LEGGIMI_rawarch.md")
        if verify:
            verify_one(tmp, jobs, quiet=True)
        os.replace(tmp, out)
    dt = (datetime.datetime.now() - t0).total_seconds()
    return out, st.st_size, os.path.getsize(out), dt, manifest.get("lossy", {}).get("added_error_sigma")


# -------------------------------------------------------- decode/verify
def decode_archive(path, jobs):
    with zipfile.ZipFile(path) as z:
        man = json.loads(z.read("manifest.json"))
        if man.get("format") != FORMAT or man.get("format_version", 99) > FORMAT_VERSION:
            raise ValueError("archivio non riconosciuto o di versione piu' recente")
        with tempfile.TemporaryDirectory() as td:
            lict, pgm = os.path.join(td, "a.lict"), os.path.join(td, "a.pgm")
            with open(lict, "wb") as f:
                f.write(z.read(man["payload"]["file"]))
            run_licmt(["d", "-j", str(jobs), lict, pgm])
            payload = read_pgm(pgm)
        meta = json.loads(z.read("metadata.json"))
        blobs = {n[len("metadata_blobs/"):]: z.read(n) for n in z.namelist() if n.startswith("metadata_blobs/")}
        if "dng_tags.json" in z.namelist():
            meta = dict(meta, __dng_tags__=json.loads(z.read("dng_tags.json")))
    R = man["raw"]; H0, W0 = R["shape"]
    if man["mode"] == "lossless":
        raw = payload[:H0, :W0]
    else:
        vt, vl, _, _ = R["visible_top_left_h_w"]
        raw = lossy_inverse(payload, vt, vl, R["cfa_pattern"], R["black_levels"], R["white_level"], man["lossy"])[:H0, :W0]
    if sha256_array(raw) != R["sha256_pixels_payload"]:
        raise RuntimeError("VERIFICA FALLITA: i pixel decodificati non corrispondono all'impronta salvata")
    if man["mode"] == "lossless" and R["sha256_pixels_payload"] != R["sha256_pixels_original"]:
        raise RuntimeError("incoerenza interna: archivio lossless con impronte diverse")
    return man, meta, blobs, raw


def verify_one(path, jobs, quiet=False):
    man, _, _, _ = decode_archive(path, jobs)
    if not quiet:
        print(f"OK  {path}  ({man['mode']}, originale {man['original']['name']})")


# ------------------------------------------------------------- restore
def rat(x, den=10000):
    if isinstance(x, (list, tuple)) and len(x) == 2:
        return [int(x[0]), int(x[1])]
    return [int(round(float(x) * den)), den]


def write_dng(path_noext, man, meta, blobs, raw):
    from pidng.core import RAW2DNG, DNGTags, Tag
    from pidng.defs import (PhotometricInterpretation, CalibrationIlluminant, DNGVersion, PreviewColorSpace)
    from pidng.dng import Type
    R = man["raw"]; vt, vl, vh, vw = R["visible_top_left_h_w"]
    img = np.ascontiguousarray(raw[vt:vt + vh, vl:vl + vw]).astype(np.uint16)
    desc, pat = R["color_desc"], R["cfa_pattern"]
    cfa = [{"R": 0, "G": 1, "B": 2}[desc[pat[i][j]]] for i in range(2) for j in range(2)]
    blk = [int(R["black_levels"][pat[i][j]]) for i in range(2) for j in range(2)]
    t = DNGTags()
    t.set(Tag.ImageWidth, vw); t.set(Tag.ImageLength, vh)
    t.set(Tag.TileWidth, vw); t.set(Tag.TileLength, vh)
    t.set(Tag.Orientation, {0: 1, 3: 3, 5: 8, 6: 6}.get(R["flip"], 1))
    t.set(Tag.PhotometricInterpretation, PhotometricInterpretation.Color_Filter_Array)
    t.set(Tag.SamplesPerPixel, 1); t.set(Tag.BitsPerSample, 16)
    t.set(Tag.CFARepeatPatternDim, [2, 2]); t.set(Tag.CFAPattern, cfa)
    t.set(Tag.BlackLevelRepeatDim, [2, 2]); t.set(Tag.BlackLevel, blk)
    t.set(Tag.WhiteLevel, int(R["white_level"]))
    cm = np.array(R["color_matrix_xyz_to_cam"]).flatten()
    if np.abs(cm).sum() > 0:
        t.set(Tag.ColorMatrix1, [rat(v) for v in cm])
        t.set(Tag.CalibrationIlluminant1, CalibrationIlluminant.D65)
    wb = R["camera_wb"]
    if wb[0] > 0 and wb[1] > 0 and wb[2] > 0:
        t.set(Tag.AsShotNeutral, [rat(wb[1] / wb[0]), rat(1.0), rat(wb[1] / wb[2])])
    t.set(Tag.DefaultCropOrigin, [0, 0]); t.set(Tag.DefaultCropSize, [vw, vh])
    t.set(Tag.BaselineExposure, [[0, 100]])
    c = man.get("core_exif", {})
    make, model = str(c.get("Make", "")).strip(), str(c.get("Model", "")).strip()
    if make: t.set(Tag.Make, make)
    if model: t.set(Tag.Model, model)
    ucm = model if model.lower().startswith(make.lower()) else (make + " " + model).strip()
    t.set(Tag.UniqueCameraModel, ucm or "rawarch")
    for key, tag in (("ExposureTime", Tag.ExposureTime), ("FNumber", Tag.FNumber), ("FocalLength", Tag.FocalLength)):
        if key in c:
            try: t.set(tag, [rat(c[key])])
            except Exception: pass
    if "ISO" in c:
        iso = c["ISO"][0] if isinstance(c["ISO"], list) else c["ISO"]
        t.set(Tag.PhotographicSensitivity, [int(iso)])
    for key, tag in (("DateTimeOriginal", Tag.DateTimeOriginal), ("LensModel", Tag.EXIFPhotoLensModel),
                     ("BodySerialNumber", Tag.EXIFPhotoBodySerialNumber), ("SubsecTimeOriginal", Tag.SubsecTimeOriginal),
                     ("Artist", Tag.Artist), ("Copyright", Tag.Copyright)):
        if key in c and str(c[key]).strip():
            t.set(tag, str(c[key]).strip())
    # Software, DNGVersion e DNGBackwardVersion li scrive pidng da solo: non duplicarli
    t.set(Tag.ImageDescription, f"rawarch {FORMAT_VERSION} ({man['mode']})")
    t.set(Tag.PreviewColorSpace, PreviewColorSpace.sRGB)
    # DNGPrivateData: tutti i metadati originali (JSON compresso) dentro il DNG stesso
    import zlib
    meta_priv = {k: v for k, v in meta.items() if k != "__dng_tags__"} if isinstance(meta, dict) else meta
    priv = b"rawarch\x00" + zlib.compress(json.dumps({"manifest": man, "metadata": meta_priv,
                                                     "blobs": {k: base64.b64encode(v).decode() for k, v in blobs.items()}}).encode(), 9)
    t.set((50740, Type.Byte), list(priv))
    warns = []
    if isinstance(meta, dict) and "__dng_tags__" in meta:
        warns = apply_dng_tags(t, meta["__dng_tags__"], (vt, vl, vh, vw))
    for wm in warns:
        print("  AVVISO:", wm, file=sys.stderr)
    w = RAW2DNG(); w.options(t, path="", compress=False)
    w.convert(img, filename=path_noext)


def restore_one(path, outdir, jobs):
    man, meta, blobs, raw = decode_archive(path, jobs)
    os.makedirs(outdir, exist_ok=True)
    stem = os.path.splitext(man["original"]["name"])[0]
    noext = os.path.join(outdir, stem)
    write_dng(noext, man, meta, blobs, raw)
    out = noext + ".dng"
    mt = man["original"]["mtime"]; os.utime(out, (mt, mt))
    return out, man


# ---------------------------------------------------------------- CLI
def expand(inputs, exts):
    for p in inputs:
        if os.path.isdir(p):
            for root, _, files in os.walk(p):
                for f in sorted(files):
                    if os.path.splitext(f)[1].lower() in exts:
                        yield os.path.join(root, f)
        else:
            yield p


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("archive", "restore", "verify"):
        licmt_info()
    ap = argparse.ArgumentParser(description="Archiviazione compatta di RAW con ripristino in DNG")
    ap.add_argument("--version", action="version", version=f"rawarch {__version__} (formato archivio {FORMAT_VERSION})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("archive"); a.add_argument("inputs", nargs="+"); a.add_argument("-o", "--out", required=True)
    a.add_argument("--mode", choices=list(MODES), default="lossless")
    a.add_argument("--no-verify", action="store_true", help="salta la verifica (SCONSIGLIATO)")
    a.add_argument("--keep-tree", action="store_true", help="replica la struttura delle sottocartelle")
    r = sub.add_parser("restore"); r.add_argument("inputs", nargs="+"); r.add_argument("-o", "--out", required=True)
    v = sub.add_parser("verify"); v.add_argument("inputs", nargs="+")
    i = sub.add_parser("info"); i.add_argument("archive")
    for p in (a, r, v):
        p.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1)
    args = ap.parse_args()
    fails = 0
    if args.cmd == "archive":
        tot_in = tot_out = 0
        for f in expand(args.inputs, RAW_EXT):
            od = args.out
            if args.keep_tree:
                base = next((p for p in args.inputs if os.path.isdir(p) and os.path.abspath(f).startswith(os.path.abspath(p))), None)
                if base:
                    od = os.path.join(args.out, os.path.relpath(os.path.dirname(f), base))
            try:
                out, si, so, dt, err = archive_one(f, od, args.mode, args.jobs, not args.no_verify)
                tot_in += si; tot_out += so
                extra = f", errore aggiunto {err:.3f}σ" if err is not None else ""
                print(f"OK  {f} -> {out}  {si/1e6:.1f} -> {so/1e6:.1f} MB ({100*so/si-100:+.1f}%), {dt:.0f} s{extra}", flush=True)
            except Exception as e:
                fails += 1
                print(f"ERRORE  {f}: {e}", file=sys.stderr, flush=True)
        if tot_in:
            print(f"Totale: {tot_in/1e9:.2f} GB -> {tot_out/1e9:.2f} GB ({100*tot_out/tot_in-100:+.1f}%)")
    elif args.cmd == "restore":
        for f in expand(args.inputs, {".rawa"}):
            try:
                out, man = restore_one(f, args.out, args.jobs)
                print(f"OK  {f} -> {out}", flush=True)
            except Exception as e:
                fails += 1
                print(f"ERRORE  {f}: {e}", file=sys.stderr, flush=True)
    elif args.cmd == "verify":
        for f in expand(args.inputs, {".rawa"}):
            try:
                verify_one(f, args.jobs)
            except Exception as e:
                fails += 1
                print(f"ERRORE  {f}: {e}", file=sys.stderr, flush=True)
    elif args.cmd == "info":
        with zipfile.ZipFile(args.archive) as z:
            man = json.loads(z.read("manifest.json"))
        print(json.dumps(man, indent=1, ensure_ascii=False))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
