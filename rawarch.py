#!/usr/bin/env python3
"""
rawarch - archiviazione compatta di file RAW (CR3, ARW, ...) con ripristino in DNG, e di TIFF (lossless, OpenZL) con
ripristino in TIFF.

  rawarch.py archive FILE_O_CARTELLE... -o CARTELLA_ARCHIVIO [--mode lossless|q025|q050|q100] [--codec openzl|licmt]
  rawarch.py restore ARCHIVI_O_CARTELLE... -o CARTELLA_RIPRISTINO
  rawarch.py verify  ARCHIVI_O_CARTELLE...
  rawarch.py info    ARCHIVIO

Vedi README.md per uso, limiti e avvertenze.
"""
import argparse, base64, datetime, hashlib, io, json, logging, os, re, shutil, struct, subprocess, sys, tempfile, threading, zipfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import numpy as np

FORMAT = "rawarch"
FORMAT_VERSION = 4            # versione massima letta; i formati 1-3 restano leggibili
RAW_FORMAT_VERSION = 4        # scritta per i RAW: rawarch 1.2.x rifiuta il formato 4 invece di leggerlo male
TIFF_FORMAT_VERSION = 3       # scritta per i TIFF: rawarch 1.1.x li rifiuta invece di leggerli male
__version__ = "1.4.0"
LICT_SUPPORTED = {1}
MODES = {"lossless": None, "q025": 0.25, "q050": 0.5, "q100": 1.0}
MODE_ORDER = ("q025", "q050", "q100")   # dal meno al piu' lossy; il fallback scende verso sinistra
MIN_STEP = 1  # passo minimo di quantizzazione in DN (anscombe_c1, lossy.min_step)
CODECS = ("openzl", "licmt")  # il primo e' il predefinito
# archivio con le impostazioni nel nome, quando NOME.rawa esiste gia' con altre impostazioni: NOME_ozl_q050.rawa
CODEC_TAGS = {"openzl": "ozl", "licmt": "licmt"}
MODE_TAGS = {"lossless": "ll", "q025": "q025", "q050": "q050", "q100": "q100"}
VARIANT_SUFFIX = re.compile(r"(ozl|licmt)_(ll|q\d{3})(_nodither)?")
CFA_SIZES = (2, 6)            # Bayer 2x2, Fujifilm X-Trans 6x6
# fasce di livello sopra il nero (DN) per il rapporto dell'errore aggiunto, con i confini tra una fascia e l'altra
ERROR_BANDS = ("<=0", "1-9", "10-99", "100-999", "1000+")
ERROR_BAND_EDGES = (0.5, 9.5, 99.5, 999.5)
BAND_MIN_SHARE = 0.005        # fasce con meno pixel di cosi' non contano per la "peggiore"
# errore aggiunto massimo (sigma) nella fascia peggiore: oltre, il file viene archiviato in lossless
LOSSY_LIMITS = {"q025": 0.11, "q050": 0.20, "q100": 0.32}
DITHER_ALGORITHM = "splitmix64_u24_subtractive"
DITHER_INDEX = "row_major_sensor"       # i = y*W + x su raw.shape (sensore intero, margini inclusi), prima del padding
DITHER_FEATURE = "dither_splitmix64_u24"
SUPPORTED_FEATURES = {DITHER_FEATURE}
SPLITMIX64_GAMMA = 0x9E3779B97F4A7C15
SPLITMIX64_M1 = 0xBF58476D1CE4E5B9
SPLITMIX64_M2 = 0x94D049BB133111EB
U64_MASK = (1 << 64) - 1
ZIP_DATE = (1980, 1, 1, 0, 0, 0)        # timestamp fisso delle voci ZIP: archivi riproducibili byte per byte
OPENZL_LEVEL = 22             # livello massimo di OpenZL (stesso intervallo di zstd)
OPENZL_PROFILE = "le-u16"
ZL_MAGIC_BASE = 0xD7B1A5C0    # i frame OpenZL iniziano con base + versione del formato (little-endian)
THUMB_EDGE = 1024             # lato lungo delle miniature JPEG affiancate agli archivi
RAW_EXT = {".cr3", ".cr2", ".arw", ".nef", ".raf", ".orf", ".rw2", ".pef", ".dng", ".srw"}
TIFF_EXT = {".tif", ".tiff"}
INPUT_EXT = RAW_EXT | TIFF_EXT
logging.getLogger("tifffile").disabled = True


class ToolError(RuntimeError):
    """Eseguibile esterno (licmt, zli) mancante o non compatibile."""


class Cancelled(Exception):
    """Lavoro interrotto su richiesta (comando 'cancel' sullo stdin in modalita' --progress json)."""


_CANCEL = threading.Event()
_CHILDREN = set()             # processi esterni in corso (anche su piu' file in parallelo), per interromperli
_CHILDREN_LOCK = threading.Lock()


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


def dist_dir():
    return "windows" if os.name == "nt" else "macos" if sys.platform == "darwin" else "linux"


def find_tool(name, env, project):
    """Cerca un eseguibile: variabile d'ambiente, incluso nell'eseguibile unico (build PyInstaller), accanto allo
    script, progetto affiancato, ../dist/<sistema>, PATH."""
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.environ.get(env)]
    bases = [os.path.join(here, name), os.path.join(here, "..", project, name),
             os.path.join(here, "..", "dist", dist_dir(), name)]
    if getattr(sys, "frozen", False):
        bases.insert(0, os.path.join(sys._MEIPASS, "tools", name))
    for base in bases:
        cands += [base + ".exe", base] if os.name == "nt" else [base, base + ".exe"]
    cands.append(shutil.which(name))                          # su Windows which() trova anche name.exe
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return os.path.abspath(c)
    return None


def find_licmt():
    exe = find_tool("licmt", "RAWARCH_LICMT", "licmt")
    if not exe:
        raise ToolError("eseguibile 'licmt' non trovato. Compila il progetto licmt ('make' o build-windows.bat in ../licmt), "
                        "mettilo nel PATH oppure indica il percorso con la variabile RAWARCH_LICMT.")
    return exe


def find_zli():
    exe = find_tool("zli", "RAWARCH_ZLI", "openzl")
    if not exe:
        raise ToolError("eseguibile 'zli' (CLI di OpenZL) non trovato. Su Windows scarica openzl-cli-windows-x64.exe dalla "
                        "release di OpenZL e rinominalo zli.exe; su Linux/macOS compila 'make zli' nel progetto openzl. "
                        "Mettilo nel PATH, in ../dist/<sistema>/ oppure indica il percorso con la variabile RAWARCH_ZLI.")
    return exe


def _run(cmd):
    """Esegue un processo esterno interrompibile (vedi _CANCEL); senza finestre di console su Windows."""
    if _CANCEL.is_set():
        raise Cancelled()
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         encoding="utf-8", errors="replace", **kw)
    with _CHILDREN_LOCK:
        _CHILDREN.add(p)
    try:
        out, err = p.communicate()
    finally:
        with _CHILDREN_LOCK:
            _CHILDREN.discard(p)
    if _CANCEL.is_set():
        raise Cancelled()
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


_TOOLS = {}


def licmt_info():
    """Versione di licmt e del bitstream; rifiuta versioni di bitstream non supportate."""
    if "licmt" not in _TOOLS:
        exe = find_licmt()
        r = _run([exe, "--version"])
        m = re.match(r"licmt (\S+) \(bitstream LICT (\d+)\)", r.stdout.strip())
        if r.returncode != 0 or not m:
            raise ToolError(f"{exe} non risponde a --version: serve licmt >= 1.0.0")
        if int(m.group(2)) not in LICT_SUPPORTED:
            raise ToolError(f"licmt usa il bitstream LICT {m.group(2)}, rawarch {__version__} supporta {sorted(LICT_SUPPORTED)}")
        _TOOLS["licmt"] = {"path": exe, "version": m.group(1), "bitstream": int(m.group(2))}
    return _TOOLS["licmt"]


def zli_info():
    """Versione della CLI di OpenZL (zli). La CLI non garantisce stabilita': ogni archivio registra la versione usata."""
    if "zli" not in _TOOLS:
        exe = find_zli()
        r = _run([exe, "--version"])
        m = re.search(r"OpenZL\.? Version (\S+)", r.stdout + r.stderr)
        if r.returncode != 0 or not m:
            raise ToolError(f"{exe} non risponde a --version come la CLI di OpenZL (zli)")
        _TOOLS["zli"] = {"path": exe, "version": m.group(1)}
    return _TOOLS["zli"]


def codec_info(codec):
    return licmt_info() if codec == "licmt" else zli_info()


def run_licmt(args):
    r = _run([licmt_info()["path"]] + args)
    if r.returncode != 0:
        raise RuntimeError("licmt fallito: " + r.stderr.strip())
    return r.stderr.strip()


def run_zli(args):
    r = _run([zli_info()["path"]] + args)
    if r.returncode != 0:
        raise RuntimeError("zli fallito: " + (r.stderr.strip() or r.stdout.strip())[-2000:])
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


# ------------------------------------------------------- codec del payload
LAYOUTS = {"bayer2x2": 2, "phase6x6": 6}   # disposizione del payload -> lato della cella che lo divide in piani


def zl_forward(a, n=2):
    """Trasformazione prima di OpenZL: gli n*n piani di fase a[dy::n, dx::n] (dy, poi dx crescenti) uno sotto l'altro,
    differenza con la riga precedente, zigzag. Tutto modulo 2^16, quindi esattamente invertibile per qualunque valore.
    Richiede dimensioni multiple di n."""
    p = np.concatenate([a[i::n, j::n] for i in range(n) for j in range(n)], axis=0)
    d = np.diff(p, axis=0, prepend=np.zeros((1, p.shape[1]), np.uint16)).view(np.int16)
    return ((d << 1) ^ (d >> 15)).view(np.uint16)


def zl_inverse(z, shape, n=2):
    H, W = shape
    d = (z >> 1) ^ -(z & 1)                                  # zigzag inverso, in uint16
    p = np.cumsum(d, axis=0, dtype=np.uint16)                # somma cumulativa modulo 2^16
    out = np.empty((H, W), np.uint16)
    for k, (i, j) in enumerate((i, j) for i in range(n) for j in range(n)):
        out[i::n, j::n] = p[k * (H // n):(k + 1) * (H // n)]
    return out


def payload_layout(codec, n):
    """licmt usa sempre la sua modalita' -b (piani 2x2: la migliore misurata anche su X-Trans); OpenZL i piani di fase
    della cella CFA (36 per X-Trans: -15 % rispetto ai piani 2x2)."""
    return "bayer2x2" if codec == "licmt" or n == 2 else "phase6x6"


def encode_payload(a, codec, layout, jobs, td):
    """Comprime l'array uint16 a (forma del sensore), riempito per replica del bordo fino a multipli del lato della
    disposizione. Ritorna (file compresso, voce 'payload' del manifesto)."""
    n = LAYOUTS[layout]
    H, W = a.shape
    payload = np.pad(a, ((0, -H % n), (0, -W % n)), mode="edge") if H % n or W % n else a
    common = {"layout": layout, "shape": [H, W], "padded_shape": list(payload.shape)}
    if codec == "licmt":
        maxval = max(int(payload.max()), 255)
        pgm, lict = os.path.join(td, "a.pgm"), os.path.join(td, "a.lict")
        write_pgm(pgm, payload, maxval)
        run_licmt(["c", "-b", "-j", str(jobs), pgm, lict])
        return lict, dict({"file": "raw.lict", "codec": "licmt", "codec_version": licmt_info()["version"],
                           "lict_bitstream": licmt_info()["bitstream"], "pgm_maxval": maxval}, **common)
    if codec == "openzl":
        src, zl = os.path.join(td, "a.u16"), os.path.join(td, "a.zl")
        np.ascontiguousarray(zl_forward(payload, n), dtype="<u2").tofile(src)
        run_zli(["compress", "-p", OPENZL_PROFILE, "-l", str(OPENZL_LEVEL), "-f", src, "-o", zl])
        with open(zl, "rb") as f:
            fv = struct.unpack("<I", f.read(4))[0] - ZL_MAGIC_BASE
        return zl, dict({"file": "raw.zl", "codec": "openzl", "codec_version": zli_info()["version"],
                         "openzl_format_version": fv if 0 <= fv < 256 else None, "level": OPENZL_LEVEL,
                         "profile": OPENZL_PROFILE, "transform": "phase-planes/row-delta/zigzag"}, **common)
    raise ValueError(f"codec sconosciuto: {codec}")


def decode_payload(z, P, jobs, td):
    """Array decodificato nella forma riempita (padded_shape); chi chiama lo ritaglia alla forma del sensore."""
    codec = P.get("codec", "licmt")                         # archivi 1.0.x: niente campo codec, sempre licmt
    layout = P.get("layout", "bayer2x2")                    # ... e niente layout: piani 2x2 di licmt -b
    if layout not in LAYOUTS:
        raise ValueError(f"disposizione del payload sconosciuta nell'archivio: {layout}")
    if codec == "licmt":
        lict, pgm = os.path.join(td, "a.lict"), os.path.join(td, "a.pgm")
        with open(lict, "wb") as f:
            f.write(z.read(P["file"]))
        run_licmt(["d", "-j", str(jobs), lict, pgm])
        return read_pgm(pgm)
    if codec == "openzl":
        zl, out = os.path.join(td, "a.zl"), os.path.join(td, "a.u16")
        with open(zl, "wb") as f:
            f.write(z.read(P["file"]))
        try:
            run_zli(["decompress", "-f", zl, "-o", out])
        except RuntimeError as e:
            raise RuntimeError(f"{e} (archivio creato con OpenZL {P.get('codec_version')}, formato frame "
                               f"{P.get('openzl_format_version')}; zli in uso: {zli_info()['version']})") from None
        H, W = P["padded_shape"]
        n = LAYOUTS[layout]
        a = np.fromfile(out, dtype="<u2")
        if a.size != H * W:
            raise RuntimeError(f"OpenZL ha prodotto {a.size} valori invece di {H * W}")
        return zl_inverse(a.reshape(n * H, W // n).astype(np.uint16), (H, W), n)
    raise ValueError(f"codec sconosciuto nell'archivio: {codec}")


# ------------------------------------------------------------ miniature
def preview_image(rp, edge=THUMB_EDGE):
    """Anteprima RGB (PIL) di un RAW aperto con rawpy: JPEG incorporato ruotato come la foto oppure, se manca o
    e' minuscolo, sviluppo rapido a mezza risoluzione. edge=None: nessun ridimensionamento."""
    from PIL import Image, ImageOps
    import rawpy
    img = None
    try:
        th = rp.extract_thumb()
        if th.format == rawpy.ThumbFormat.JPEG:
            img = Image.open(io.BytesIO(th.data)); img.load()
            if img.getexif().get(0x0112, 1) != 1:
                img = ImageOps.exif_transpose(img)
            else:
                rot = {3: Image.Transpose.ROTATE_180, 5: Image.Transpose.ROTATE_90, 6: Image.Transpose.ROTATE_270}
                if int(rp.sizes.flip) in rot:
                    img = img.transpose(rot[int(rp.sizes.flip)])
        elif th.format == rawpy.ThumbFormat.BITMAP:
            img = Image.fromarray(th.data)
    except Exception:
        img = None
    if img is None or max(img.size) < min(edge or 1024, 1024) // 2:
        img = Image.fromarray(rp.postprocess(half_size=True, use_camera_wb=True, output_bps=8))
    img = img.convert("RGB")
    if edge:
        img.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    return img


def write_thumbnail(img, path, man, archive_name):
    """JPEG affiancato all'archivio, con data di scatto e fotocamera (ordinamento corretto nei programmi di foto) e il
    riferimento all'archivio e all'impronta del file originale in ImageDescription."""
    c = man.get("core_exif", {})
    ex = img.getexif()
    ex[0x010E] = f"rawarch: {archive_name} sha256={man['original']['sha256']}"
    ex[0x0131] = f"rawarch {__version__}"
    for tag, key in ((0x010F, "Make"), (0x0110, "Model"), (0x013B, "Artist"), (0x8298, "Copyright")):
        if str(c.get(key, "")).strip():
            ex[tag] = str(c[key]).strip()
    sub = ex.get_ifd(0x8769)
    if str(c.get("DateTimeOriginal", "")).strip():
        ex[0x0132] = sub[0x9003] = str(c["DateTimeOriginal"]).strip()
    if str(c.get("LensModel", "")).strip():
        sub[0xA434] = str(c["LensModel"]).strip()
    tmp = path + ".partial"
    img.save(tmp, "JPEG", quality=82, optimize=True, exif=ex)
    os.replace(tmp, path)
    mt = man["original"]["mtime"]; os.utime(path, (mt, mt))


def delete_original(path):
    """Elimina definitivamente l'originale (niente Cestino: su molti dischi/reti non e' disponibile)."""
    os.remove(path)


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


def jpeg_exif(jpg):
    """Blocco TIFF dell'EXIF (segmento APP1 'Exif\\0\\0') di un JPEG, o None."""
    o = 2 if jpg[:2] == b"\xff\xd8" else len(jpg)
    while o + 4 <= len(jpg) and jpg[o] == 0xFF:
        marker, size = jpg[o + 1], struct.unpack(">H", jpg[o + 2:o + 4])[0]
        if marker == 0xE1 and jpg[o + 4:o + 10] == b"Exif\x00\x00":
            return jpg[o + 10:o + 2 + size]
        if marker in (0xDA, 0xD9):                            # inizio dei dati compressi: niente piu' intestazioni
            break
        o += 2 + size
    return None


def raf_metadata(path):
    """Fujifilm RAF (ne' TIFF ne' ISO-BMFF): intestazione con sei uint32 big-endian a 84 byte (JPEG incorporato,
    intestazione CFA, dati CFA: posizione e lunghezza). L'EXIF sta nel JPEG incorporato."""
    with open(path, "rb") as f:
        head = f.read(108)
        jo, jl, ho, hl, co, cl = struct.unpack(">6I", head[84:108])
        f.seek(jo); jpg = f.read(jl)
        f.seek(ho); cfa_hdr = f.read(hl)
        f.seek(0); raf_hdr = f.read(jo)
    meta = {"RAF": {"format_version": head[16:20].decode("latin1"), "directory_version": head[60:64].decode("latin1"),
                    "camera": head[28:60].rstrip(b"\x00").decode("latin1"),
                    "jpeg_offset": jo, "jpeg_length": jl, "cfa_header_offset": ho, "cfa_header_length": hl,
                    "cfa_offset": co, "cfa_length": cl}}
    blobs = {"RAF_header.bin": raf_hdr, "RAF_CFA_header.bin": cfa_hdr}
    exif = jpeg_exif(jpg)
    flat = {}
    if exif is not None:
        blobs["EXIF.tiff"] = exif
        meta["IFD0"] = tiff_tags(exif)
        flat.update(meta["IFD0"])
        if isinstance(flat.get("ExifTag"), dict):
            flat.update(flat["ExifTag"])
        if isinstance(flat.get("GPSTag"), dict):
            flat["GPS"] = flat["GPSTag"]
    else:
        meta["__errore__"] = "EXIF non trovato nel JPEG incorporato"
    return meta, blobs, flat


def extract_metadata(path):
    """Ritorna (metadati_json, blob_verbatim{nome: bytes}, core_exif)."""
    with open(path, "rb") as f:
        head = f.read(64)
    meta, blobs = {}, {}
    if head[:16] == b"FUJIFILMCCD-RAW ":                        # Fujifilm RAF
        try:
            meta, blobs, flat = raf_metadata(path)
        except Exception as e:                                   # i pixel si archiviano comunque
            meta, flat = {"__errore__": f"intestazione RAF non leggibile: {e}"}, {}
    elif head[4:8] == b"ftyp" and b"crx" in head[8:16]:        # Canon CR3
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
            v = flat.get(n)
            if isinstance(v, (str, bytes)):
                v = v.strip("\x00 " if isinstance(v, str) else b"\x00 ") or None   # es. Copyright "\x00" nei RAF
            if v is not None:
                core[key] = v; break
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
    from rawarch_vendor.pidng.dng import Type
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
def check_cfa(pattern, desc):
    """Lato n della cella CFA (2 Bayer, 6 X-Trans); errore chiaro per ogni altro sensore."""
    a = np.array(pattern) if pattern is not None else None
    if a is None or a.ndim != 2 or a.shape[0] != a.shape[1] or a.shape[0] not in CFA_SIZES \
            or sorted(set(chr(desc[p]) for p in a.ravel())) != ["B", "G", "R"]:
        shape = "x".join(map(str, a.shape)) if a is not None else "nessuno"
        raise ValueError(f"schema CFA non supportato ({shape}): solo Bayer 2x2 e X-Trans 6x6 RGB "
                         "(niente Foveon, monocromatici, CFA a 4 colori)")
    return a.shape[0]


def same_colour_pairs(pattern, desc):
    """Coppie di fasi della cella CFA vicine (orizzontale, verticale, diagonali) e dello stesso colore, scelte in modo
    che ogni pixel stia in una sola coppia: [(i, j, dy, dx)], primo pixel alla fase (i, j), secondo a (+dy, +dx)."""
    n = len(pattern)
    col = lambda i, j: chr(desc[pattern[i % n][j % n]])
    used, pairs = set(), []
    for i in range(n):
        for j in range(n):
            if (i, j) in used:
                continue
            for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
                q = ((i + dy) % n, (j + dx) % n)
                if q != (i, j) and q not in used and col(i, j) == col(*q):
                    pairs.append((i, j, dy, dx)); used |= {(i, j), q}
                    break
    return pairs


def fit_noise(vis, pattern, desc, black, white=None):
    """Stima sigma^2 = g*S + r per un mosaico qualunque: differenze tra pixel vicini dello stesso colore
    (var(diff)/2) in blocchi piatti, a fasce di livello, percentile basso. Elabora poche righe per volta (RAM).
    I blocchi con pixel saturi vengono esclusi: la saturazione reale di una fase CFA puo' essere sotto il
    white_level dichiarato (es. il verde del Nikon D90 si blocca a 3840 con white_level 4095) e i pixel bloccati
    hanno varianza zero, che altrimenti tira giu' la retta fino a far diventare g negativo."""
    n = len(pattern)
    pairs = same_colour_pairs(pattern, desc)
    if not pairs:
        raise ValueError("schema CFA senza pixel vicini dello stesso colore: modalita' lossy non supportata")
    P = len(pairs)
    Bc = max(2, int(round(8 / np.sqrt(P))))                  # celle per lato del blocco: circa 64 differenze per blocco
    h, w = vis.shape
    Hb, Wb = ((h - 1) // n) // Bc, ((w - 1) // n - 1) // Bc  # blocchi interi con il vicino dentro l'immagine
    if Hb < 1 or Wb < 1:
        raise ValueError("immagine troppo piccola per stimare il rumore")
    # soglia di saturazione per fase CFA: il minimo tra il massimo osservato in quella fase e il white_level
    phases = {(i, j) for i, j, dy, dx in pairs} | {((i + dy) % n, (j + dx) % n) for i, j, dy, dx in pairs}
    clip = {}
    for i, j in phases:
        top = int(vis[i::n, j::n].max()) if vis[i::n, j::n].size else 0
        clip[i, j] = min(top, int(white)) if white is not None else top
    dvars, ms = [], []
    excluded = 0
    step = max(1, 256 // (n * Bc))                           # righe di blocchi per passata
    for b0 in range(0, Hb, step):
        b1 = min(b0 + step, Hb)
        c0, c1, nc = b0 * Bc, b1 * Bc, Wb * Bc
        D, L, C = [], [], []
        for i, j, dy, dx in pairs:
            ra = vis[i + n * c0:i + n * c1:n, n + j:n + j + n * nc:n]
            rb = vis[i + dy + n * c0:i + dy + n * c1:n, n + j + dx:n + j + dx + n * nc:n]
            a, b = ra.astype(np.float64), rb.astype(np.float64)
            D.append(a - b)
            L.append((a + b) / 2 - (black[pattern[i][j]] + black[pattern[(i + dy) % n][(j + dx) % n]]) / 2)
            C.append(((ra >= clip[i, j]) | (rb >= clip[(i + dy) % n, (j + dx) % n])).astype(np.uint8))
        blk = lambda x: np.stack(x).reshape(P, b1 - b0, Bc, Wb, Bc).transpose(1, 3, 0, 2, 4).reshape(-1, P, Bc * Bc)
        # varianza dentro ogni tipo di coppia, poi media: un gradiente sposta la media delle differenze in modo diverso
        # per ogni direzione (dx = +1, 0, -1) e mescolarle gonfierebbe la varianza. Senza distorsione per gruppo, poi
        # *(N-1)/N come la varianza su N campioni di 1.0.x: con una coppia per cella (Bayer) e' esattamente quella
        N = P * Bc * Bc
        keep = blk(C).sum(axis=(1, 2)) == 0                   # blocchi senza pixel saturi
        excluded += int((~keep).sum())
        if keep.any():
            v = blk(D).var(2, ddof=1).mean(1) * ((N - 1) / N) / 2
            m = blk(L).mean((1, 2))
            dvars.append(v[keep]); ms.append(m[keep])
    if not dvars:
        raise ValueError("troppo pochi blocchi uniformi per stimare il rumore (tutti saturi?)")
    dvar, m = np.concatenate(dvars), np.concatenate(ms)
    gain, read, diag = _fit_levels(dvar, m, P * (Bc * Bc - 1) + 1)
    diag.update(stimatore="coppie_stesso_colore", coppie_per_cella=P, celle_per_blocco=Bc,
                blocchi_saturi_esclusi=excluded,
                soglie_saturazione=[[i, j, int(clip[i, j])] for i, j in sorted(phases)])
    return gain, read, diag


def _fit_levels(dvar, m, N):
    """Retta sigma^2 = g*S + r sulle varianze dei blocchi piatti (5o percentile per fascia di livello).
    N - 1: gradi di liberta' della varianza di un blocco (correzione del percentile basso)."""
    hi = np.percentile(m, 99.5)
    edges = np.unique(np.concatenate([np.linspace(-20, 60, 5), np.geomspace(60, max(hi, 120), 16)]))
    corr = 1 - 1.645 * np.sqrt(2 / (N - 1))
    xs, ys = [], []
    for lo, up in zip(edges[:-1], edges[1:]):
        s = (m >= lo) & (m < up)
        if s.sum() >= 100:
            xs.append(m[s].mean()); ys.append(np.percentile(dvar[s], 5) / corr)
    if len(xs) < 4:
        raise ValueError("troppo pochi blocchi uniformi per stimare il rumore")
    xs, ys = np.array(xs), np.array(ys)
    ok = np.isfinite(xs) & np.isfinite(ys) & (ys > 0)       # varianze nulle o non valide non entrano nel fit pesato
    if int(ok.sum()) < 4:
        raise ValueError("troppo pochi blocchi uniformi per stimare il rumore")
    xs, ys = xs[ok], ys[ok]
    A = np.vstack([np.clip(xs, 0, None), np.ones_like(xs)]).T
    wgt = 1 / np.maximum(ys, 1e-3)
    gain, read = np.linalg.lstsq(A * wgt[:, None], ys * wgt, rcond=None)[0]
    if not (gain > 0):
        raise ValueError(f"stima del rumore non plausibile (g={gain:.4f})")
    read = max(float(read), 1.0)
    return float(gain), read, {"livelli": [round(float(x), 1) for x in xs],
                               "sigma_misurata": [round(float(np.sqrt(y)), 2) for y in ys]}


def fit_noise_g1g2(vis, pattern, desc, black):
    """Stima di rawarch 1.0.x, solo Bayer: differenze G1-G2 nella cella 2x2 (per confronto con fit_noise)."""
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
    return _fit_levels(dvar, m, B * B)


CHUNK = 256   # righe elaborate per volta: limita la RAM sui file molto grandi


def black_map(shape, top, left, pattern, black, r0=0, r1=None):
    """Livello del nero di ogni pixel: fase ((y - top) mod n, (x - left) mod n) rispetto all'origine visibile."""
    n = len(pattern)
    r1 = shape[0] if r1 is None else r1
    yy = (np.arange(r0, r1) - top) % n
    xx = (np.arange(shape[1]) - left) % n
    pat = np.array(pattern)[yy[:, None], xx[None, :]]
    return np.array(black, dtype=np.float64)[pat]


# Dithering sottrattivo (formato 4): generatore SplitMix64 contro-based, identico su ogni piattaforma. Il seme e' il
# primo uint64 big-endian dello SHA-256 del file originale; l'indice e' quello del sensore intero (raw.shape).
def splitmix64(seed, i):
    """Output di SplitMix64 per (seed, i) in aritmetica uint64 con wrap; e' lo stesso della sequenza con stato seed."""
    z = (int(seed) + (int(i) + 1) * SPLITMIX64_GAMMA) & U64_MASK
    z = ((z ^ (z >> 30)) * SPLITMIX64_M1) & U64_MASK
    z = ((z ^ (z >> 27)) * SPLITMIX64_M2) & U64_MASK
    return z ^ (z >> 31)


def dither_scalar(seed, i):
    """d_i scalare in (-0.5, 0.5): 24 bit alti di SplitMix64, esatti in double."""
    return ((splitmix64(seed, i) >> 40) + 0.5) / 16777216.0 - 0.5


def dither_array(seed, idx):
    """Versione vettoriale (NumPy) di dither_scalar; idx e' l'indice row-major del sensore."""
    with np.errstate(over="ignore"):
        z = np.uint64(seed) + (np.asarray(idx, dtype=np.uint64) + np.uint64(1)) * np.uint64(SPLITMIX64_GAMMA)
        z = (z ^ (z >> np.uint64(30))) * np.uint64(SPLITMIX64_M1)
        z = (z ^ (z >> np.uint64(27))) * np.uint64(SPLITMIX64_M2)
        z ^= z >> np.uint64(31)
    return ((z >> np.uint64(40)).astype(np.float64) + 0.5) / 16777216.0 - 0.5


def dither_seed_from_sha256(sha256_hex):
    return int.from_bytes(bytes.fromhex(sha256_hex)[:8], "big")


def format_dither_seed(seed):
    return f"0x{int(seed):016x}"


def parse_dither_seed(text):
    if not isinstance(text, str) or not re.fullmatch(r"0[xX][0-9a-fA-F]{16}", text):
        raise ValueError("lossy.dither.seed non valido nell'archivio (atteso 0x e 16 cifre esadecimali)")
    return int(text, 16)


def dither_spec(seed):
    return {"algorithm": DITHER_ALGORITHM, "seed": format_dither_seed(seed), "index": DITHER_INDEX}


def dither_seed_from_params(p):
    """None se il manifesto non prevede dithering (campo assente o null); altrimenti il seme, dopo aver controllato
    algoritmo e indice. Un algoritmo o indice sconosciuto viene rifiutato, mai ignorato."""
    d = p.get("dither")
    if d is None:
        return None
    if not isinstance(d, dict):
        raise ValueError("lossy.dither non valido nell'archivio")
    alg = d.get("algorithm")
    if alg != DITHER_ALGORITHM:
        raise ValueError(f"algoritmo di dithering sconosciuto nell'archivio: {alg!r}")
    idx = d.get("index")
    if idx != DITHER_INDEX:
        raise ValueError(f"indice di dithering sconosciuto nell'archivio: {idx!r}")
    return parse_dither_seed(d.get("seed"))


def check_required_features(man):
    """Rifiuta un archivio che richiede funzionalita' che questa versione non conosce."""
    rf = man.get("required_features", [])
    if not isinstance(rf, list) or not all(isinstance(x, str) for x in rf):
        raise ValueError("required_features non valido nel manifesto")
    unknown = [x for x in rf if x not in SUPPORTED_FEATURES]
    if unknown:
        raise ValueError("archivio non leggibile: richiede funzionalita' non supportate: " + ", ".join(unknown))
    return rf


# Trasformazioni lossy. "offset_v1" (rawarch 1.0.x, formato 1): T = (2/g)*sqrt(g*(S+o) + r); l'offset o entra anche
# nel modello di rumore e vicino al nero il passo diventa molto piu' grande di k*sigma. "anscombe_c1" (formato 2):
# radice per S >= 0, retta con lo stesso valore e la stessa pendenza in S = 0 sotto il nero; passo = k*sigma ovunque.
def lossy_forward(raw, top, left, pattern, black, white, g, r, k):
    """Trasformazione offset_v1 (rawarch 1.0.x): resta invariata per decodificare gli archivi di formato 1."""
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


def lossy_inverse(idx, top, left, pattern, black, white, p, width=None):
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


def c1_knee(g, r, k, m):
    """Ginocchio della retta: (S1, s1) con s1 = sigma(S1). Senza passo minimo (m = 0) o se gia' k*sqrt(r) >= m e'
    S1 = 0, s1 = sqrt(r); altrimenti s1 = m/k e S1 = (s1^2 - r)/g > 0, il livello dove il passo k*sigma vale m DN."""
    if m > 0 and k * np.sqrt(r) < m:
        s1 = m / k
        return (s1 * s1 - r) / g, s1
    return 0.0, float(np.sqrt(r))


def anscombe_c1(S, g, r, k=1.0, m=0):
    """T(S) = (2/g)*sqrt(g*S + r) per S >= S1, T1 + (S - S1)/s1 per S < S1, con T1 = (2/g)*s1 (vedi c1_knee):
    stessi valore e pendenza (1/s1) in S1. Sopra S1 dT/dS = 1/sigma(S); sotto, il passo k*s1 vale almeno m DN."""
    S1, s1 = c1_knee(g, r, k, m)
    T1 = (2 / g) * s1
    return np.where(S >= S1, (2 / g) * np.sqrt(g * np.maximum(S, S1) + r), T1 + (S - S1) / s1)


def anscombe_c1_inverse(T, g, r, k=1.0, m=0):
    """S(T) = ((T*g/2)^2 - r)/g se T >= T1, altrimenti S1 + (T - T1)*s1. IEEE double, operazioni in quest'ordine."""
    S1, s1 = c1_knee(g, r, k, m)
    T1 = (2 / g) * s1
    return np.where(T >= T1, ((T * g / 2) ** 2 - r) / g, S1 + (T - T1) * s1)


def lossy_forward_v2(raw, top, left, pattern, black, white, g, r, k, m=None, dither_seed=None):
    """Trasformazione anscombe_c1 (vedi anscombe_c1), q = round(T/k + d) se dither_seed non e' None (dithering
    sottrattivo, d = dither_array(seed, i)), altrimenti round(T/k): il passo e' k*sigma(S) a ogni livello, anche al
    nero e sotto, ma mai sotto m DN (passi piu' fini degli interi costano bit senza aggiungere precisione)."""
    m = MIN_STEP if m is None else m
    q = np.empty(raw.shape, dtype=np.int32)
    W = raw.shape[1]
    sat = raw >= white
    for r0 in range(0, raw.shape[0], CHUNK):
        r1 = min(r0 + CHUNK, raw.shape[0])
        S = raw[r0:r1].astype(np.float64) - black_map(raw.shape, top, left, pattern, black, r0, r1)
        x = anscombe_c1(S, g, r, k, m) / k
        if dither_seed is None:
            q[r0:r1] = np.round(x)
        else:
            idx = np.arange(r0 * W, r1 * W, dtype=np.uint64).reshape(r1 - r0, W)
            d = np.where(sat[r0:r1], 0.0, dither_array(dither_seed, idx))   # i saturi non vengono mai ditherizzati
            q[r0:r1] = np.round(x + d)
    if (~sat).any():
        qmin = int(q[~sat].min())
        qsat = int(q[~sat].max()) + 1
    else:
        qmin = int(q.min())
        qsat = int(q.max()) + 1
    q[sat] = qsat
    q -= qmin
    if q.max() > 65535:
        raise ValueError("indici di quantizzazione fuori scala")
    p = {"transform": "anscombe_c1", "g": g, "r": r, "k": k, "min_step": m, "qmin": qmin, "qsat": qsat}
    if dither_seed is not None:
        p["dither"] = dither_spec(dither_seed)
    return q.astype(np.uint16), p


def lossy_inverse_v2(idx, top, left, pattern, black, white, p, width=None):
    """Inversa di anscombe_c1, in IEEE double nell'ordine scritto (la verifica confronta l'impronta SHA-256):
    con dither q_orig = q + qmin, T = (q_orig - d)*k, altrimenti T = q_orig*k; S = anscombe_c1_inverse(T),
    valore = clip(round(S + b), 0, white - 1); q == qsat -> white. min_step assente vale 0 (nessun passo minimo).
    width e' la larghezza del sensore (raw.shape[1]) per l'indice del dither, anche se idx e' il payload riempito."""
    out = np.empty(idx.shape, dtype=np.uint16)
    W = idx.shape[1] if width is None else width
    seed = dither_seed_from_params(p)
    for r0 in range(0, idx.shape[0], CHUNK):
        r1 = min(r0 + CHUNK, idx.shape[0])
        q = idx[r0:r1].astype(np.int64) + p["qmin"]
        if seed is None:
            T = q.astype(np.float64) * p["k"]
        else:
            rows = np.arange(r0, r1, dtype=np.uint64)[:, None]
            cols = np.arange(idx.shape[1], dtype=np.uint64)[None, :]
            d = dither_array(seed, rows * np.uint64(W) + cols)
            T = (q.astype(np.float64) - d) * p["k"]
        S = anscombe_c1_inverse(T, p["g"], p["r"], p["k"], p.get("min_step", 0))
        o = np.clip(np.round(S + black_map(idx.shape, top, left, pattern, black, r0, r1)), 0, white - 1)
        o[q == p["qsat"]] = white
        out[r0:r1] = o
    return out


LOSSY_INVERSE = {"offset_v1": lossy_inverse, "anscombe_c1": lossy_inverse_v2}


def lossy_inverse_for(p):
    """Inversa indicata nel manifesto: senza campo transform (formato 1) e' offset_v1 con l'offset o salvato."""
    t = p.get("transform", "offset_v1")
    if t not in LOSSY_INVERSE:
        raise ValueError(f"trasformazione lossy sconosciuta nell'archivio: {t}")
    return LOSSY_INVERSE[t]


def added_error(raw, final, top, left, pattern, black, g, r):
    """Errore aggiunto in unita' di sigma: RMS su tutti i pixel e, per fascia di livello sopra il nero (ERROR_BANDS),
    quota di pixel e RMS. Ritorna (rms, {fascia: {"share", "rms_sigma"}})."""
    acc, n = 0.0, 0
    bacc, bn = np.zeros(len(ERROR_BANDS)), np.zeros(len(ERROR_BANDS), dtype=np.int64)
    for r0 in range(0, raw.shape[0], CHUNK):
        r1 = min(r0 + CHUNK, raw.shape[0])
        a = raw[r0:r1].astype(np.float64)
        S = a - black_map(raw.shape, top, left, pattern, black, r0, r1)
        e2 = ((final[r0:r1].astype(np.float64) - a) / np.sqrt(g * np.clip(S, 0, None) + r)) ** 2
        acc += float(e2.sum()); n += a.size
        band = np.digitize(S, ERROR_BAND_EDGES).ravel()
        bacc += np.bincount(band, weights=e2.ravel(), minlength=len(ERROR_BANDS))
        bn += np.bincount(band, minlength=len(ERROR_BANDS))
    bands = {name: {"share": round(float(bn[i] / n), 4),
                    "rms_sigma": round(float(np.sqrt(bacc[i] / bn[i])), 4) if bn[i] else None}
             for i, name in enumerate(ERROR_BANDS)}
    return float(np.sqrt(acc / n)), bands


def worst_band(bands):
    """(fascia, errore) peggiore tra quelle con almeno BAND_MIN_SHARE dei pixel, o None."""
    c = [(v["rms_sigma"], k) for k, v in bands.items() if v["rms_sigma"] is not None and v["share"] >= BAND_MIN_SHARE]
    return (max(c)[1], max(c)[0]) if c else None


# --------------------------------------------------------- sorgenti TIFF
# Scansioni, export sviluppati, stack astronomici: solo lossless e solo OpenZL (le modalita' q presuppongono il modello
# di rumore di un sensore raw lineare). Archivi di formato 3, ripristinati come TIFF con gli stessi pixel e tag.
TIFF_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8, 18: 8}
TIFF_IFD_POINTERS = {34665, 34853, 40965}   # IFD EXIF, GPS, Interoperability (quest'ultimo dentro l'EXIF)
# Tag dell'IFD principale che descrivono la struttura del file, non l'immagine: li riscrive write_tiff.
TIFF_STRUCT_CODES = {256, 257, 258, 259, 262, 266, 273, 277, 278, 279, 284, 317, 322, 323, 324, 325, 338, 339, 347,
                     513, 514, 529, 530, 531, 532}
TIFF_PROFILES = {1: "u8", 2: "le-u16", 4: "le-u32", 8: "le-u64"}   # profilo di zli per byte per campione
PHOTOMETRIC = {0: "MinIsWhite", 1: "MinIsBlack", 2: "RGB", 3: "Palette", 4: "Mask", 5: "CMYK", 6: "YCbCr", 8: "CIELab"}


def is_tiff_source(path):
    return os.path.splitext(path)[1].lower() in TIFF_EXT


def read_tiff_image(path):
    """Pixel dell'immagine principale come array (H, W, C) e Photometric. Errore chiaro per tutto cio' che andrebbe
    perso: piu' pagine, sottoimmagini, livelli Photoshop, canali extra, colori diversi da scala di grigi e RGB."""
    import tifffile
    with tifffile.TiffFile(path) as tf:
        if len(tf.pages) > 1:
            raise ValueError(f"TIFF con {len(tf.pages)} pagine o immagini: si archiviano solo TIFF a immagine singola")
        p = tf.pages[0]
        with open(path, "rb") as f:                             # codici letti in proprio: tifffile scarta i tag che
            bo, big, first = _tiff_header(f)                    # non riesce a interpretare
            codes = {e[0] for e in _tiff_ifd(f, first, bo, big)}
        if 330 in codes:                                        # SubIFDs
            raise ValueError("TIFF con sottoimmagini (SubIFDs): non supportato")
        if 37724 in codes:                                      # ImageSourceData
            raise ValueError("TIFF con livelli Photoshop: salvalo appiattito (senza livelli) per archiviarlo")
        if 338 in codes:                                        # ExtraSamples
            raise ValueError("TIFF con canali extra (alfa, maschere): non supportato")
        ph, spp = int(p.photometric), int(p.samplesperpixel)
        if ph == 6 and spp == 3 and int(p.compression) == 7:   # JPEG in YCbCr: tifffile lo decodifica in RGB
            ph = 2
        if not ((ph in (0, 1) and spp == 1) or (ph == 2 and spp == 3)):
            raise ValueError(f"TIFF {PHOTOMETRIC.get(ph, ph)} con {spp} canali: si archiviano solo scala di grigi e RGB")
        if p.dtype is None or p.dtype.kind not in "uif" or p.bitspersample not in (8, 16, 32, 64):
            raise ValueError(f"TIFF a {p.bitspersample} bit per campione ({p.dtype}): servono 8, 16, 32 o 64 bit")
        a, axes = p.asarray(), p.axes
    if axes == "YX":
        a = a[:, :, None]
    elif axes == "SYX":                                          # PlanarConfiguration 2: un piano per canale
        a = a.transpose(1, 2, 0)
    elif axes != "YXS":
        raise ValueError(f"TIFF con dimensioni {axes}: non supportato")
    return np.ascontiguousarray(a, dtype=a.dtype.newbyteorder("=")), ph


def sha256_image(a):
    """Impronta dei pixel di un TIFF: (H, W, C) come tre uint32 little-endian, il tipo numpy little-endian (dtype.str,
    es. '<u2' o '|u1') seguito da un byte 0, poi i campioni little-endian in ordine riga, colonna, canale."""
    dt = a.dtype.newbyteorder("<")
    h = hashlib.sha256()
    h.update(struct.pack("<III", *a.shape))
    h.update(dt.str.encode() + b"\0")
    h.update(np.ascontiguousarray(a, dtype=dt).tobytes())
    return h.hexdigest()


def float_order(u):
    """Bit di un float letti come intero con segno, con i bit di valore invertiti nei negativi: l'ordine degli interi
    diventa quello dei float e valori vicini restano vicini. Applicata due volte restituisce l'originale."""
    s = u.view(np.dtype(f"i{u.dtype.itemsize}"))
    return (s ^ ((s >> (8 * u.dtype.itemsize - 1)) & np.iinfo(s.dtype).max)).view(u.dtype)


def planes_forward(a):
    """Trasformazione prima di OpenZL per i TIFF: i C piani (H, W) uno sotto l'altro come interi senza segno della
    stessa larghezza (i float passano da float_order), differenza con la riga precedente, zigzag. Tutto modulo 2^bit."""
    n = a.dtype.itemsize
    u = np.ascontiguousarray(a.transpose(2, 0, 1)).view(np.dtype(f"u{n}"))
    if a.dtype.kind == "f":
        u = float_order(u)
    p = u.reshape(-1, u.shape[-1])
    d = np.diff(p, axis=0, prepend=np.zeros((1, p.shape[1]), p.dtype)).view(np.dtype(f"i{n}"))
    return ((d << 1) ^ (d >> (8 * n - 1))).view(p.dtype)


def planes_inverse(z, shape, dtype):
    """z: (C*H, W) senza segno; ritorna l'array (H, W, C) di tipo dtype."""
    H, W, C = shape
    d = (z >> 1) ^ -(z & 1)                                  # zigzag inverso
    p = np.cumsum(d, axis=0, dtype=z.dtype)                  # somma cumulativa modulo 2^bit
    if dtype.kind == "f":
        p = float_order(p)
    return np.ascontiguousarray(p.reshape(C, H, W).transpose(1, 2, 0)).view(dtype)


def encode_tiff_payload(img, td):
    n = img.dtype.itemsize
    src, zl = os.path.join(td, "a.bin"), os.path.join(td, "a.zl")
    planes_forward(img).astype(np.dtype(f"u{n}").newbyteorder("<")).tofile(src)
    run_zli(["compress", "-p", TIFF_PROFILES[n], "-l", str(OPENZL_LEVEL), "-f", src, "-o", zl])
    with open(zl, "rb") as f:
        fv = struct.unpack("<I", f.read(4))[0] - ZL_MAGIC_BASE
    tr = "planes/float-order/row-delta/zigzag" if img.dtype.kind == "f" else "planes/row-delta/zigzag"
    return zl, {"file": "image.zl", "codec": "openzl", "codec_version": zli_info()["version"],
                "openzl_format_version": fv if 0 <= fv < 256 else None, "level": OPENZL_LEVEL,
                "profile": TIFF_PROFILES[n], "layout": "planes", "shape": list(img.shape),
                "dtype": img.dtype.newbyteorder("<").str, "transform": tr}


def decode_tiff_payload(z, P, td):
    if P.get("codec") != "openzl" or P.get("layout") != "planes":
        raise ValueError(f"payload TIFF sconosciuto nell'archivio: {P.get('codec')}/{P.get('layout')}")
    zl, out = os.path.join(td, "a.zl"), os.path.join(td, "a.bin")
    with open(zl, "wb") as f:
        f.write(z.read(P["file"]))
    try:
        run_zli(["decompress", "-f", zl, "-o", out])
    except RuntimeError as e:
        raise RuntimeError(f"{e} (archivio creato con OpenZL {P.get('codec_version')}, formato frame "
                           f"{P.get('openzl_format_version')}; zli in uso: {zli_info()['version']})") from None
    H, W, C = P["shape"]
    dtype = np.dtype(P["dtype"]).newbyteorder("=")
    a = np.fromfile(out, dtype=np.dtype(f"u{dtype.itemsize}").newbyteorder("<"))
    if a.size != H * W * C:
        raise RuntimeError(f"OpenZL ha prodotto {a.size} valori invece di {H * W * C}")
    return planes_inverse(a.astype(a.dtype.newbyteorder("=")).reshape(C * H, W), (H, W, C), dtype)


def _tiff_header(f):
    """(ordine dei byte '<' o '>', BigTIFF, posizione del primo IFD)."""
    f.seek(0)
    head = f.read(16)
    if head[:2] not in (b"II", b"MM"):
        raise ValueError("non e' un file TIFF")
    bo = "<" if head[:2] == b"II" else ">"
    big = struct.unpack(bo + "H", head[2:4])[0] == 43
    return bo, big, struct.unpack(bo + "Q", head[8:16])[0] if big else struct.unpack(bo + "I", head[4:8])[0]


def _tiff_ifd(f, off, bo, big):
    """Voci di un IFD: [(codice, tipo, conteggio, byte del valore nell'ordine del file o None se il tipo e' ignoto)]."""
    O, esz = ("Q", 20) if big else ("I", 12)
    f.seek(off)
    n = struct.unpack(bo + ("Q" if big else "H"), f.read(8 if big else 2))[0]
    raw = f.read(n * esz)
    out = []
    for i in range(n):
        e = raw[i * esz:(i + 1) * esz]
        code, typ, count = struct.unpack(bo + "HH" + O, e[:4 + struct.calcsize(O)])
        field = e[4 + struct.calcsize(O):]
        if typ not in TIFF_TYPE_SIZES:
            out.append((code, typ, count, None)); continue
        size = TIFF_TYPE_SIZES[typ] * count
        if size <= len(field):
            val = field[:size]
        else:
            f.seek(struct.unpack(bo + O, field)[0]); val = f.read(size)
        out.append((code, typ, count, val))
    return out


def tiff_tag_tree(path):
    """Tag dell'immagine principale da riportare nel TIFF ripristinato, byte per byte nell'ordine dei byte del file,
    con gli IFD EXIF, GPS e Interoperability: {"byteorder", "tags": [{code, type, count, b64}], "sub": {codice: nodo}}.
    Esclusi i tag di struttura (TIFF_STRUCT_CODES), che write_tiff riscrive."""
    with open(path, "rb") as f:
        bo, big, first = _tiff_header(f)

        def node(off, depth):
            tags, sub = [], {}
            for code, typ, count, val in _tiff_ifd(f, off, bo, big):
                if val is None or (depth == 0 and code in TIFF_STRUCT_CODES):
                    continue
                if code in TIFF_IFD_POINTERS and depth < 2:
                    p = struct.unpack(bo + ("Q" if len(val) == 8 else "I"), val[:8 if len(val) == 8 else 4])[0]
                    sub[str(code)] = node(p, depth + 1)
                else:
                    tags.append({"code": code, "type": typ, "count": count, "b64": base64.b64encode(val).decode()})
            return {"tags": tags, "sub": sub}

        return dict(byteorder=bo, **node(first, 0))


def tiff_orientation(tree):
    t = next((t for t in tree.get("tags", []) if t["code"] == 274 and t["type"] == 3), None)
    return struct.unpack(tree["byteorder"] + "H", base64.b64decode(t["b64"])[:2])[0] if t else 1


def write_tiff(path, img, photometric, tree):
    """TIFF non compresso (strisce da circa 1 MB) nell'ordine dei byte dell'originale: tag di struttura riscritti, tutti
    gli altri tag dell'immagine principale e gli IFD EXIF/GPS/Interoperability copiati byte per byte. BigTIFF solo se
    il file supererebbe i 4 GB o se un tag usa i tipi a 64 bit."""
    bo = tree.get("byteorder", "<")
    H, W, C = img.shape
    data = np.ascontiguousarray(img, dtype=img.dtype.newbyteorder(bo))
    rps = max(1, min(H, (1 << 20) // (W * C * img.dtype.itemsize)))

    def walk(node):
        yield from node["tags"]
        for s in node["sub"].values():
            yield from walk(s)
    tags = list(walk(tree))
    big = (data.nbytes + sum(len(t["b64"]) for t in tags) + 16 * (H // rps + 1) + (1 << 16) > 0xFFFFFFFF
           or any(t["type"] in (16, 17, 18) for t in tags))
    O, osz, LT = ("Q", 8, 16) if big else ("I", 4, 4)
    pk = lambda typ, vals: struct.pack(f"{bo}{len(vals)}{ {3: 'H', 4: 'I', 16: 'Q'}[typ] }", *vals)

    with open(path, "wb") as f:
        f.write((b"II" if bo == "<" else b"MM") + (struct.pack(bo + "HHHQ", 43, 8, 0, 0) if big else struct.pack(bo + "HI", 42, 0)))
        offsets, counts = [], []
        for r0 in range(0, H, rps):
            b = data[r0:r0 + rps].tobytes()
            offsets.append(f.tell()); counts.append(len(b)); f.write(b)

        def write_ifd(entries):
            if f.tell() % 2:
                f.write(b"\0")
            off = f.tell()
            entries.sort(key=lambda e: e[0])
            pos = off + (8 if big else 2) + len(entries) * (4 + 2 * osz) + osz
            body, extra = [], b""
            for code, typ, count, val in entries:
                if len(val) <= osz:
                    field = val.ljust(osz, b"\0")
                else:
                    extra += b"\0" * ((pos + len(extra)) % 2)
                    field = struct.pack(bo + O, pos + len(extra)); extra += val
                body.append(struct.pack(bo + "HH" + O, code, typ, count) + field)
            f.write(struct.pack(bo + ("Q" if big else "H"), len(entries)) + b"".join(body) + struct.pack(bo + O, 0) + extra)
            return off

        def write_node(node, more=()):
            entries = [(t["code"], t["type"], t["count"], base64.b64decode(t["b64"])) for t in node["tags"]] + list(more)
            for code, s in node["sub"].items():
                entries.append((int(code), 18 if big else 4, 1, pk(16 if big else 4, [write_node(s)])))
            return write_ifd(entries)

        bits, sf = 8 * img.dtype.itemsize, {"u": 1, "i": 2, "f": 3}[img.dtype.kind]
        ifd0 = write_node(tree, [
            (256, 4, 1, pk(4, [W])), (257, 4, 1, pk(4, [H])), (258, 3, C, pk(3, [bits] * C)), (259, 3, 1, pk(3, [1])),
            (262, 3, 1, pk(3, [photometric])), (273, LT, len(offsets), pk(LT, offsets)), (277, 3, 1, pk(3, [C])),
            (278, 4, 1, pk(4, [rps])), (279, LT, len(counts), pk(LT, counts)), (284, 3, 1, pk(3, [1])),
            (339, 3, C, pk(3, [sf] * C))])
        f.seek(8 if big else 4)
        f.write(struct.pack(bo + O, ifd0))


def tiff_preview(img, photometric=1, orientation=1, edge=THUMB_EDGE):
    """Anteprima RGB (PIL) dei pixel di un TIFF. Interi senza segno sull'intera scala, float e interi con segno tra lo
    0,05 e il 99,95 percentile; dati lineari scuri (mediana sotto il 10 %, es. stack astronomici) stirati in automatico
    come la STF di PixInsight (mediana al 25 %). Ruotata secondo Orientation."""
    from PIL import Image
    H, W, C = img.shape
    edge = edge or max(H, W)                                 # None: piena risoluzione
    s = max(1, max(H, W) // (2 * edge))
    a = img[::s, ::s].astype(np.float64)
    if img.dtype.kind == "u":
        a /= np.iinfo(img.dtype).max
    else:
        fin = a[np.isfinite(a)]
        lo, hi = np.percentile(fin, (0.05, 99.95)) if fin.size else (0.0, 1.0)
        a = (np.nan_to_num(a, nan=lo, posinf=hi, neginf=lo) - lo) / (hi - lo if hi > lo else 1.0)
    a = np.clip(a, 0, 1)
    if photometric == 0:                                     # MinIsWhite: 0 e' il bianco
        a = 1 - a
    med = float(np.median(a))
    if med < 0.1:
        c0 = max(0.0, med - 2.8 * 1.4826 * float(np.median(np.abs(a - med))))
        a = np.clip((a - c0) / (1 - c0), 0, 1)
        x = (med - c0) / (1 - c0)
        if 0 < x < 1:                                        # funzione dei mezzitoni con MTF(x) = 0,25
            m = x * 0.75 / (x * 0.5 + 0.25)
            a = (m - 1) * a / ((2 * m - 1) * a - m)
    a8 = (np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8)
    im = Image.fromarray(a8[:, :, 0], "L").convert("RGB") if C == 1 else Image.fromarray(a8, "RGB")
    T = Image.Transpose
    rot = {2: T.FLIP_LEFT_RIGHT, 3: T.ROTATE_180, 4: T.FLIP_TOP_BOTTOM, 5: T.TRANSPOSE, 6: T.ROTATE_270,
           7: T.TRANSVERSE, 8: T.ROTATE_90}
    if orientation in rot:
        im = im.transpose(rot[orientation])
    im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    return im


def tiff_source_preview(path, edge=THUMB_EDGE):
    img, ph = read_tiff_image(path)
    return tiff_preview(img, ph, tiff_orientation(tiff_tag_tree(path)), edge)


# ------------------------------------------------------------- archive
def _noreport(event, **kw):
    pass


def stage(report, name):
    """Punto di controllo tra le fasi: interrompe se richiesto, altrimenti segnala la fase."""
    if _CANCEL.is_set():
        raise Cancelled()
    report("stage", stage=name)


def archive_created(st):
    """Data dell'archivio deterministica: mtime dell'originale in UTC (stessa su ogni macchina/fuso orario)."""
    return datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def zip_put(z, name, data=None, src=None):
    """Voce ZIP con timestamp e permessi fissi: lo stesso contenuto da' gli stessi byte su ogni piattaforma."""
    info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = 0o644 << 16
    with z.open(info, "w") as f:
        if src is not None:
            with open(src, "rb") as s:
                shutil.copyfileobj(s, f, 1 << 20)
        else:
            f.write(data)


def write_zip(tmp, manifest, meta, blobs, extra, comp):
    """Scrive l'archivio: manifesto, metadati, blocchi verbatim, voci JSON aggiuntive {nome: oggetto}, payload, README."""
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        zip_put(z, "manifest.json", json.dumps(manifest, indent=1, ensure_ascii=False).encode("utf-8"))
        zip_put(z, "metadata.json", json.dumps(meta, indent=1, ensure_ascii=False).encode("utf-8"))
        for name in sorted(blobs):
            zip_put(z, "metadata_blobs/" + name, blobs[name])
        for name in sorted(extra):
            zip_put(z, name, json.dumps(extra[name], ensure_ascii=False).encode("utf-8"))
        zip_put(z, manifest["payload"]["file"], src=comp)
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "README.md")
        if os.path.exists(src):
            zip_put(z, "LEGGIMI_rawarch.md", src=src)


def archive_one(path, outdir, mode, jobs, verify=True, codec=CODECS[0], thumb=False, report=_noreport, dither=True,
                name=None):
    """name: nome dell'archivio in outdir (predefinito: nome dell'originale con estensione .rawa)."""
    if is_tiff_source(path):
        return archive_tiff(path, outdir, mode, jobs, verify, codec, thumb, report, name=name)
    import rawpy
    t0 = datetime.datetime.now()
    st = os.stat(path)
    stage(report, "read")
    meta, blobs, core = extract_metadata(path)
    thumb_img = None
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
        if thumb:
            stage(report, "thumbnail")
            try:
                thumb_img = preview_image(rp)
            except Exception as e:
                report("warning", message=f"miniatura non generata: {e}")
    n = check_cfa(pattern, desc)
    if raw.ndim != 2:
        raise ValueError("raw non a singolo piano (es. pixel-shift o sRAW): non supportato")
    vis = (int(s.top_margin), int(s.left_margin), int(s.height), int(s.width))
    H0, W0 = raw.shape
    software = {"rawarch": __version__, "libraw": libraw, "rawpy": rawpy.__version__, "numpy": np.__version__,
                "rawarch_format": RAW_FORMAT_VERSION}
    if codec == "licmt":
        software.update(licmt=licmt_info()["version"], lict_bitstream=licmt_info()["bitstream"])
    else:
        software.update(zli=zli_info()["version"])
    orig_sha = sha256_file(path)
    manifest = {
        # sempre formato 4, anche lossless: rawarch 1.2.x lo rifiuta invece di decodificarlo male
        "format": FORMAT, "format_version": RAW_FORMAT_VERSION, "mode": mode,
        "original": {"name": os.path.basename(path), "size": st.st_size, "mtime": st.st_mtime,
                     "sha256": orig_sha},
        "raw": {"shape": [H0, W0], "visible_top_left_h_w": list(vis), "cfa_pattern": pattern, "cfa_repeat": [n, n],
                "color_desc": "".join(chr(c) for c in desc), "black_levels": black, "white_level": white,
                "color_matrix_xyz_to_cam": cmat, "camera_wb": wb, "flip": flip,
                "sha256_pixels_original": sha256_array(raw)},
        "core_exif": core,
        "software": software,
        "created": archive_created(st),
    }
    os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, name or os.path.splitext(os.path.basename(path))[0] + ".rawa")
    tmp = out + ".partial"
    try:
        with tempfile.TemporaryDirectory() as td:
            fallback, rejected = None, []
            if mode != "lossless":
                stage(report, "noise")
                vt, vl, vh, vw = vis
                try:
                    gain, read, diag = fit_noise(raw[vt:vt + vh, vl:vl + vw], pattern, desc, black, white)
                except ValueError as e:
                    fallback = {"requested_mode": mode, "reason": f"stima del rumore non riuscita ({e})"}
                else:
                    seed = dither_seed_from_sha256(orig_sha) if dither else None
                    chosen = None
                    for cand in reversed(MODE_ORDER[:MODE_ORDER.index(mode) + 1]):
                        payload_c, params_c = lossy_forward_v2(raw, vt, vl, pattern, black, white, gain, read,
                                                               MODES[cand], dither_seed=seed)
                        final_c = lossy_inverse_v2(payload_c, vt, vl, pattern, black, white, params_c, W0)
                        # errore misurato solo sull'area visibile: margini mascherati e padding (es. Sony) non sono immagine
                        err_c, bands_c = added_error(raw[vt:vt + vh, vl:vl + vw],
                                                     final_c[vt:vt + vh, vl:vl + vw], 0, 0, pattern, black, gain, read)
                        worst_c = worst_band(bands_c)
                        if worst_c and worst_c[1] > LOSSY_LIMITS[cand]:
                            rejected.append({"mode": cand, "reason": (
                                f"errore aggiunto {worst_c[1]:.3f}σ nella fascia {worst_c[0]} DN, oltre il limite di "
                                f"{LOSSY_LIMITS[cand]:.2f}σ per {cand}")})
                            continue
                        chosen = (cand, payload_c, params_c, final_c, err_c, bands_c)
                        break
                    if chosen is not None:
                        cand, payload, params, final, err, bands = chosen
                        manifest["mode"] = cand
                        manifest["lossy"] = dict(params, noise_fit=diag, added_error_sigma=round(err, 4),
                                                 error_by_band=bands)
                        if "dither" in params:
                            manifest["required_features"] = [DITHER_FEATURE]
                        if rejected:
                            fallback = {"requested_mode": mode, "reason": rejected[0]["reason"], "rejected": rejected}
                            manifest["fallback"] = fallback
                            report("warning", message=f"{rejected[0]['reason']}: archiviato in {cand} invece di {mode}")
                    else:
                        fallback = {"requested_mode": mode, "reason": rejected[0]["reason"], "rejected": rejected}
                if fallback is not None and "lossy" not in manifest:
                    # mai un archivio lossy fuori dai limiti promessi: si ripiega sul lossless e lo si dice
                    manifest["mode"] = "lossless"
                    manifest["fallback"] = fallback
                    if rejected:
                        chain = "; ".join(f"{x['mode']}: {x['reason']}" for x in rejected)
                        msg = f"{chain}: archiviato in lossless invece di {mode}"
                    else:
                        msg = f"{fallback['reason']}: archiviato in lossless invece di {mode}"
                    report("warning", message=msg)
            if manifest["mode"] == "lossless":
                payload = raw
                final = raw
            manifest["raw"]["sha256_pixels_payload"] = sha256_array(final)
            stage(report, "encode")
            comp, manifest["payload"] = encode_payload(payload, codec, payload_layout(codec, n), jobs, td)
            stage(report, "write")
            dngt = extract_dng_tags(path)
            write_zip(tmp, manifest, meta, blobs, {"dng_tags.json": dngt} if dngt is not None else {}, comp)
            if verify:
                stage(report, "verify")
                verify_one(tmp, jobs, quiet=True)
            publish(tmp, out)
    except BaseException:                                    # annullato o fallito: niente .partial
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    if thumb_img is not None:
        try:
            write_thumbnail(thumb_img, out + ".jpg", manifest, os.path.basename(out))
        except Exception as e:
            report("warning", message=f"miniatura non scritta: {e}")
    dt = (datetime.datetime.now() - t0).total_seconds()
    return out, st.st_size, os.path.getsize(out), dt, manifest.get("lossy", {}).get("added_error_sigma")


def archive_tiff(path, outdir, mode, jobs, verify=True, codec=CODECS[0], thumb=False, report=_noreport, dither=True,
                 name=None):
    """Archivio di formato 3 di un TIFF: sempre lossless, sempre OpenZL (una richiesta diversa viene registrata come
    fallback, o segnalata per il codec)."""
    import tifffile
    t0 = datetime.datetime.now()
    st = os.stat(path)
    stage(report, "read")
    img, photometric = read_tiff_image(path)
    meta, blobs, core = extract_metadata(path)
    tree = tiff_tag_tree(path)
    thumb_img = None
    if thumb:
        stage(report, "thumbnail")
        try:
            thumb_img = tiff_preview(img, photometric, tiff_orientation(tree))
        except Exception as e:
            report("warning", message=f"miniatura non generata: {e}")
    if codec != "openzl":
        report("warning", message=f"i TIFF si comprimono solo con openzl: usato openzl invece di {codec}")
    manifest = {
        "format": FORMAT, "format_version": TIFF_FORMAT_VERSION, "mode": "lossless", "source": "tiff",
        "original": {"name": os.path.basename(path), "size": st.st_size, "mtime": st.st_mtime,
                     "sha256": sha256_file(path)},
        "image": {"shape": list(img.shape), "dtype": img.dtype.newbyteorder("<").str, "photometric": photometric,
                  "sha256_pixels": sha256_image(img)},
        "core_exif": core,
        "software": {"rawarch": __version__, "tifffile": tifffile.__version__, "numpy": np.__version__,
                     "zli": zli_info()["version"], "rawarch_format": TIFF_FORMAT_VERSION},
        "created": archive_created(st),
    }
    if mode != "lossless":
        reason = "le modalita' con perdita valgono solo per i RAW"
        manifest["fallback"] = {"requested_mode": mode, "reason": reason}
        report("warning", message=f"{reason}: archiviato in lossless invece di {mode}")
    os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, name or os.path.splitext(os.path.basename(path))[0] + ".rawa")
    tmp = out + ".partial"
    try:
        with tempfile.TemporaryDirectory() as td:
            stage(report, "encode")
            comp, manifest["payload"] = encode_tiff_payload(img, td)
            stage(report, "write")
            write_zip(tmp, manifest, meta, blobs, {"tiff_tags.json": tree}, comp)
        if verify:
            stage(report, "verify")
            verify_one(tmp, jobs, quiet=True)
        publish(tmp, out)
    except BaseException:                                    # annullato o fallito: niente .partial
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    if thumb_img is not None:
        try:
            write_thumbnail(thumb_img, out + ".jpg", manifest, os.path.basename(out))
        except Exception as e:
            report("warning", message=f"miniatura non scritta: {e}")
    dt = (datetime.datetime.now() - t0).total_seconds()
    return out, st.st_size, os.path.getsize(out), dt, None


# -------------------------------------------------------- decode/verify
def read_manifest(path):
    with zipfile.ZipFile(path) as z:
        return json.loads(z.read("manifest.json"))


def decode_archive(path, jobs):
    with zipfile.ZipFile(path) as z:
        man = json.loads(z.read("manifest.json"))
        if man.get("format") != FORMAT or man.get("format_version", 99) > FORMAT_VERSION:
            raise ValueError("archivio non riconosciuto o di versione piu' recente")
        features = check_required_features(man)
        if man["format_version"] < 4 and features:
            raise ValueError("required_features non previsto nei formati precedenti al 4")
        if man.get("source", "raw") != "raw":
            if man.get("source") != "tiff" or man["format_version"] < 3:
                raise ValueError(f"origine sconosciuta nell'archivio: {man.get('source')}")
            with tempfile.TemporaryDirectory() as td:
                img = decode_tiff_payload(z, man["payload"], td)
            meta = dict(json.loads(z.read("metadata.json")), __tiff_tags__=json.loads(z.read("tiff_tags.json")))
            if sha256_image(img) != man["image"]["sha256_pixels"]:
                raise RuntimeError("VERIFICA FALLITA: i pixel decodificati non corrispondono all'impronta salvata")
            return man, meta, {}, img
        if man["format_version"] >= 2 and man["mode"] != "lossless" and "transform" not in man.get("lossy", {}):
            raise ValueError("archivio di formato 2 o superiore senza lossy.transform: manifesto non valido")
        p = man["lossy"] if man["mode"] != "lossless" else None
        has_dither = bool(p is not None and p.get("dither") is not None)
        if has_dither:
            if man["format_version"] < 4:
                raise ValueError("dithering non previsto nei formati precedenti al 4")
            if DITHER_FEATURE not in features:
                raise ValueError("manifesto incoerente: lossy.dither senza dither_splitmix64_u24 in required_features")
            seed = dither_seed_from_params(p)
            if seed != dither_seed_from_sha256(man["original"]["sha256"]):
                raise ValueError("manifesto incoerente: lossy.dither.seed non corrisponde a original.sha256")
        elif DITHER_FEATURE in features:
            raise ValueError("manifesto incoerente: required_features dichiara il dithering ma lossy.dither manca")
        inverse = lossy_inverse_for(p) if p is not None else None
        with tempfile.TemporaryDirectory() as td:
            payload = decode_payload(z, man["payload"], jobs, td)
        meta = json.loads(z.read("metadata.json"))
        blobs = {n[len("metadata_blobs/"):]: z.read(n) for n in z.namelist() if n.startswith("metadata_blobs/")}
        if "dng_tags.json" in z.namelist():
            meta = dict(meta, __dng_tags__=json.loads(z.read("dng_tags.json")))
    R = man["raw"]; H0, W0 = R["shape"]
    if man["mode"] == "lossless":
        raw = payload[:H0, :W0]
    else:
        vt, vl, _, _ = R["visible_top_left_h_w"]
        raw = inverse(payload, vt, vl, R["cfa_pattern"], R["black_levels"], R["white_level"], man["lossy"], W0)[:H0, :W0]
    if sha256_array(raw) != R["sha256_pixels_payload"]:
        raise RuntimeError("VERIFICA FALLITA: i pixel decodificati non corrispondono all'impronta salvata")
    if man["mode"] == "lossless" and R["sha256_pixels_payload"] != R["sha256_pixels_original"]:
        raise RuntimeError("incoerenza interna: archivio lossless con impronte diverse")
    return man, meta, blobs, raw


def verify_one(path, jobs, quiet=False):
    man, _, _, _ = decode_archive(path, jobs)
    if not quiet:
        print(f"OK  {path}  ({man['mode']}, {man['payload'].get('codec', 'licmt')}, originale {man['original']['name']})")
    return man


# ------------------------------------------------------------- restore
def rat(x, den=10000):
    if isinstance(x, (list, tuple)) and len(x) == 2:
        return [int(x[0]), int(x[1])]
    return [int(round(float(x) * den)), den]


def write_dng(path_noext, man, meta, blobs, raw, report=_noreport):
    # pidng 4.0.9 incluso (solo la parte Python, licenza MIT): stesso DNG su ogni sistema, nessun compilatore su Windows
    from rawarch_vendor.pidng.core import RAW2DNG, DNGTags, Tag
    from rawarch_vendor.pidng.defs import (PhotometricInterpretation, CalibrationIlluminant, DNGVersion, PreviewColorSpace)
    from rawarch_vendor.pidng.dng import Type
    R = man["raw"]; vt, vl, vh, vw = R["visible_top_left_h_w"]
    img = np.ascontiguousarray(raw[vt:vt + vh, vl:vl + vw]).astype(np.uint16)
    desc, pat = R["color_desc"], R["cfa_pattern"]
    n = len(pat)                                             # schema relativo all'origine visibile, come il DNG
    cfa = [{"R": 0, "G": 1, "B": 2}[desc[pat[i][j]]] for i in range(n) for j in range(n)]
    blk = [int(R["black_levels"][pat[i][j]]) for i in range(n) for j in range(n)]
    blk_dim = [n, n]
    if n > 2 and len(set(blk)) == 1:                         # X-Trans con nero uguale ovunque: un solo valore
        blk, blk_dim = blk[:1], [1, 1]
    t = DNGTags()
    t.set(Tag.ImageWidth, vw); t.set(Tag.ImageLength, vh)
    t.set(Tag.TileWidth, vw); t.set(Tag.TileLength, vh)
    t.set(Tag.Orientation, {0: 1, 3: 3, 5: 8, 6: 6}.get(R["flip"], 1))
    t.set(Tag.PhotometricInterpretation, PhotometricInterpretation.Color_Filter_Array)
    t.set(Tag.SamplesPerPixel, 1); t.set(Tag.BitsPerSample, 16)
    t.set(Tag.CFARepeatPatternDim, [n, n]); t.set(Tag.CFAPattern, cfa)
    t.set(Tag.BlackLevelRepeatDim, blk_dim); t.set(Tag.BlackLevel, blk)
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
    t.set(Tag.ImageDescription, f"rawarch {man.get('format_version', 1)} ({man['mode']})")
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
        report("warning", message=wm)
    w = RAW2DNG(); w.options(t, path="", compress=False)
    w.convert(img, filename=path_noext)


def restored_name(man, archive=None):
    """RAW: nome dell'originale con estensione .dng; TIFF: il nome dell'originale. Un archivio con le impostazioni nel
    nome (NOME_ozl_q050.rawa, vedi archive_variant_name) da' NOME_ozl_q050.dng: accanto a NOME.rawa non si scontrano."""
    name = man["original"]["name"] if man.get("source") == "tiff" else os.path.splitext(man["original"]["name"])[0] + ".dng"
    if archive:
        stem, ext = os.path.splitext(name)
        a = os.path.splitext(os.path.basename(archive))[0]
        if a.startswith(stem + "_") and VARIANT_SUFFIX.fullmatch(a[len(stem) + 1:]):
            name = a + ext
    return name


def restore_variant(od, name, n):
    """Nome del ripristino in conflitto: NOME_d.EXT per n=1, NOME_d2.EXT per n=2, ecc."""
    stem, ext = os.path.splitext(name)
    return os.path.join(od, f"{stem}_d{'' if n == 1 else n}{ext}")


def restore_target(od, name):
    """File di uscita del ripristino: od/name, oppure il primo libero tra NOME_d.EXT, NOME_d2.EXT, ... se name esiste
    gia' (per esempio l'originale, ripristinando nella cartella degli originali): un file esistente non viene mai
    sostituito."""
    out = os.path.join(od, name)
    n = 0
    while os.path.exists(out):
        n += 1
        out = restore_variant(od, name, n)
    return out


def existing_restore(od, name):
    """Primo file gia' ripristinato con suffisso _d/_dN per name, o None (usato da --skip-existing)."""
    n, found = 1, None
    while True:
        p = restore_variant(od, name, n)
        if not os.path.exists(p):
            return found
        found = found or p
        n += 1


def is_original(path, man):
    """path e' l'originale archiviato (stessa dimensione e SHA-256 del manifesto), non un ripristino precedente."""
    try:
        o = man["original"]
        return o["size"] == os.path.getsize(path) and o["sha256"] == sha256_file(path)
    except Exception:
        return False


def restore_one(path, outdir, jobs, report=_noreport, name=None):
    """name: nome del file ripristinato in outdir (predefinito: restored_name)."""
    stage(report, "decode")
    man, meta, blobs, raw = decode_archive(path, jobs)
    stage(report, "write")
    os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, name or restored_name(man, path))
    stem, ext = os.path.splitext(out)
    tmp = stem + ".partial" + ext                            # nome definitivo solo a file completo
    try:
        if man.get("source") == "tiff":
            write_tiff(tmp, raw, man["image"]["photometric"], meta["__tiff_tags__"])
        else:
            write_dng(tmp[:-4], man, meta, blobs, raw, report)   # pidng aggiunge .dng
        publish(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    mt = man["original"]["mtime"]; os.utime(out, (mt, mt))
    return out, man


# ---------------------------------------------------------------- CLI
def expand(inputs, exts, recursive=True, exclude=None):
    """File con le estensioni indicate; nelle cartelle anche le sottocartelle se recursive. exclude: cartella da
    saltare (l'uscita, se sta dentro l'ingresso: i DNG ripristinati non vengono riarchiviati per sbaglio)."""
    ex = os.path.normcase(os.path.abspath(exclude)) if exclude else None
    for p in inputs:
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if recursive and os.path.normcase(os.path.abspath(os.path.join(root, d))) != ex)
                for f in sorted(files):
                    if os.path.splitext(f)[1].lower() in exts:
                        yield os.path.join(root, f)
        else:
            yield p


def out_dir_for(f, inputs, out, keep_tree):
    """Cartella di uscita di f: con keep_tree replica il percorso relativo alla cartella di ingresso che lo contiene."""
    if keep_tree:
        fa = os.path.abspath(f)
        for p in inputs:
            pa = os.path.abspath(p)
            try:
                inside = os.path.isdir(p) and os.path.commonpath([fa, pa]) == pa
            except ValueError:                                   # unita' diverse su Windows
                inside = False
            if inside:
                return os.path.normpath(os.path.join(out, os.path.relpath(os.path.dirname(fa), pa)))
    return out


def clashes(targets):
    """Gruppi di file di ingresso che finirebbero sullo stesso file di uscita."""
    seen = {}
    for src, dst in targets:
        seen.setdefault(os.path.normcase(os.path.abspath(dst)), []).append(src)
    return [v for v in seen.values() if len(v) > 1]


def publish(tmp, out):
    """Da' al file completo il nome definitivo, senza mai sostituire un file esistente (l'originale, un altro archivio)."""
    if os.path.exists(out):
        raise FileExistsError(f"{out} esiste gia': non sovrascritto")
    os.replace(tmp, out)


def same_original(rawa, src):
    try:
        o = read_manifest(rawa)["original"]
        return o["size"] == os.path.getsize(src) and o["sha256"] == sha256_file(src)
    except Exception:
        return False


def requested_settings(src, mode, codec, dither):
    """Impostazioni di compressione che avrebbe l'archivio di src: versione del formato, codec, modalita' richiesta,
    dithering. I TIFF hanno sempre le stesse (formato 3, openzl, lossless), qualunque cosa si chieda."""
    if is_tiff_source(src):
        return {"format_version": TIFF_FORMAT_VERSION, "codec": "openzl", "mode": "lossless", "dither": False}
    return {"format_version": RAW_FORMAT_VERSION, "codec": codec, "mode": mode,
            "dither": bool(dither) and mode != "lossless"}


def archive_settings(man):
    """Le stesse impostazioni lette dal manifesto di un archivio esistente. Un lossy ripiegato sul lossless conta con la
    modalita' richiesta (stesso comando, stesso risultato); il dithering richiesto non vi e' registrato e non conta."""
    if man.get("source") == "tiff":
        return {"format_version": man.get("format_version"), "codec": "openzl", "mode": "lossless", "dither": False}
    mode = (man.get("fallback") or {}).get("requested_mode", man.get("mode"))
    lossy = man.get("lossy")
    dither = bool(lossy.get("dither")) if lossy else None
    return {"format_version": man.get("format_version"), "codec": (man.get("payload") or {}).get("codec"),
            "mode": mode, "dither": dither}


def same_settings(have, want):
    return all(have[k] == want[k] for k in ("format_version", "codec", "mode")) and \
        (have["dither"] is None or have["dither"] == want["dither"])


def archive_variant_name(src, settings):
    """NOME_<ozl|licmt>_<ll|q025|q050|q100>[_nodither].rawa: l'archivio con altre impostazioni di un file gia' archiviato."""
    s = settings
    tag = f"{CODEC_TAGS[s['codec']]}_{MODE_TAGS[s['mode']]}" + ("_nodither" if s["mode"] != "lossless" and not s["dither"] else "")
    return f"{os.path.splitext(os.path.basename(src))[0]}_{tag}.rawa"


def archive_target(src, od, settings):
    """Dove archiviare src. ("write", percorso) su un file che non esiste; ("skip", percorso) se un archivio dello stesso
    originale con le stesse impostazioni esiste gia'; ("error", messaggio) altrimenti. Prova NOME.rawa, poi il nome con
    le impostazioni (archive_variant_name). Un archivio esistente non viene mai sostituito."""
    names = (os.path.splitext(os.path.basename(src))[0] + ".rawa", archive_variant_name(src, settings))
    digest = None
    for name in names:
        p = os.path.join(od, name)
        if not os.path.exists(p):
            return "write", p
        try:
            man = read_manifest(p)
        except Exception:
            continue                                         # non e' un archivio leggibile: resta com'e'
        o = man.get("original") or {}
        if o.get("size") != os.path.getsize(src):
            continue
        digest = digest or sha256_file(src)
        if o.get("sha256") == digest and same_settings(archive_settings(man), settings):
            return "skip", p
    return "error", (f"{' e '.join(os.path.join(od, n) for n in names)} esistono gia' (altro file o altre impostazioni): "
                     "non sovrascritti")


class Reporter:
    """Messaggi per le persone (testo) oppure, con --progress json, un evento JSON per riga su stdout (per la GUI)."""

    def __init__(self, as_json):
        self.json = as_json
        self._lock = threading.Lock()

    def event(self, event, **kw):
        if self.json:
            line = json.dumps(dict(event=event, **kw))
            with self._lock:
                print(line, flush=True)

    def text(self, msg, err=False):
        if not self.json:
            with self._lock:
                print(msg, file=sys.stderr if err else sys.stdout, flush=True)

    def fatal(self, msg):
        self.event("fatal", message=msg)
        self.text("ERRORE: " + msg, err=True)

    def for_file(self, i):
        """Callback per archive_one/restore_one: fasi e avvisi del file i."""
        def report(event, **kw):
            self.event(event, i=i, **kw)
            if event == "warning":
                self.text("  AVVISO: " + kw["message"], err=True)
        return report


_STOP = threading.Event()     # finisci il file in corso, poi fermati


def _control_loop():
    """Comandi dalla GUI sullo stdin: 'stop' (dopo il file in corso) e 'cancel' (subito, file in corso scartato)."""
    try:
        for line in sys.stdin:
            if line.strip() == "stop":
                _STOP.set()
            elif line.strip() == "cancel":
                _STOP.set(); _CANCEL.set()
                with _CHILDREN_LOCK:
                    procs = list(_CHILDREN)
                for p in procs:
                    try:
                        p.kill()
                    except Exception:
                        pass
    except Exception:
        pass


def cmd_archive(args, rep):
    plan = []
    for f in expand(args.inputs, INPUT_EXT, not args.no_recursive, args.out):
        od = out_dir_for(f, args.inputs, args.out, args.keep_tree)
        plan.append((f, od, os.path.join(od, os.path.splitext(os.path.basename(f))[0] + ".rawa")))
    clash = clashes([(f, out) for f, _, out in plan])
    if clash:
        rep.fatal("stesso archivio di destinazione per " + "; ".join(", ".join(g) for g in clash)
                  + ". Usa --keep-tree o rinomina i file: nessun file elaborato.")
        return 2
    if any(is_tiff_source(f) for f, _, _ in plan):
        zli_info()                                           # i TIFF richiedono zli anche con --codec licmt
    sizes = [os.path.getsize(f) for f, _, _ in plan]
    rep.event("start", cmd="archive", total=len(plan), bytes=sum(sizes), codec=args.codec, mode=args.mode)
    tot_in = tot_out = ok = fails = skipped = 0
    dither = not getattr(args, "no_dither", False)
    # OpenZL e' single-thread per file (zli): -j significa file elaborati in parallelo.
    # licmt e' gia' multi-thread al suo interno: -j resta il numero di thread per file.
    workers = max(1, min(args.jobs, len(plan))) if args.codec == "openzl" else 1
    inner_jobs = args.jobs if args.codec == "licmt" else 1
    pending = {}                                             # future -> (i, f, out, target, size)
    cancelled = stopped = False

    def finish_ok(i, f, out, size, res):
        nonlocal tot_in, tot_out, ok
        out_path, si, so, dt, err = res
        deleted = False
        if args.delete_originals:                            # solo dopo che l'archivio e' verificato e definitivo
            try:
                delete_original(f); deleted = True
            except Exception as e:
                rep.for_file(i)("warning", message=f"originale non eliminato: {e}")
        tot_in += si; tot_out += so; ok += 1
        thumb = out_path + ".jpg" if args.thumbs and os.path.exists(out_path + ".jpg") else None
        man = read_manifest(out_path)
        worst = worst_band(man["lossy"]["error_by_band"]) if err is not None else None
        rep.event("done", i=i, path=f, out=out_path, in_bytes=si, out_bytes=so, seconds=round(dt, 1),
                  added_error_sigma=err, worst_band=worst and {"band": worst[0], "rms_sigma": worst[1]},
                  mode=man["mode"], fallback=man.get("fallback"), thumbnail=thumb, deleted=deleted)
        extra = f", errore aggiunto {err:.3f}σ" if err is not None else ""
        extra += f" (fascia peggiore {worst[0]} DN: {worst[1]:.3f}σ)" if worst else ""
        extra += f", in {man['mode']} invece di {man['fallback']['requested_mode']}" if "fallback" in man else ""
        extra += ", originale eliminato" if deleted else ""
        rep.text(f"OK  {f} -> {out_path}  {si/1e6:.1f} -> {so/1e6:.1f} MB ({100*so/si-100:+.1f}%), {dt:.0f} s{extra}")

    with ThreadPoolExecutor(max_workers=workers) as ex:
        next_i = 0
        while True:
            while len(pending) < workers and next_i < len(plan) and not stopped and not cancelled:
                if _STOP.is_set():
                    stopped = True
                    rep.event("stopped", remaining=len(plan) - next_i)
                    break
                (f, od, out), size = plan[next_i], sizes[next_i]
                i = next_i
                next_i += 1
                try:
                    action, target = archive_target(f, od, requested_settings(f, args.mode, args.codec, dither))
                except Exception as e:
                    action, target = "error", str(e)
                if action == "skip":                         # stesso originale, stesse impostazioni: gia' fatto
                    skipped += 1
                    rep.event("skip", i=i, path=f, out=target, bytes=size)
                    rep.text(f"SALTATO  {f}: {target} gia' presente con le stesse impostazioni")
                    continue
                if action == "error":
                    fails += 1
                    rep.event("error", i=i, path=f, message=target)
                    rep.text(f"ERRORE  {f}: {target}", err=True)
                    continue
                rep.event("file", i=i, path=f, bytes=size)
                report = rep.for_file(i)
                if os.path.basename(target) != os.path.basename(out):
                    report("warning", message=f"{out} esiste gia' con altre impostazioni: archiviato come {target}")
                fut = ex.submit(archive_one, f, od, args.mode, inner_jobs, not args.no_verify, args.codec, args.thumbs,
                                report, dither=dither, name=os.path.basename(target))
                pending[fut] = (i, f, out, target, size)
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done:
                i, f, out, target, size = pending.pop(fut)
                try:
                    res = fut.result()
                except Cancelled:
                    cancelled = True
                    rep.event("cancelled", i=i, path=f)
                    rep.text("Interrotto: il file in corso non e' stato archiviato.", err=True)
                    for pf, pj in list(pending.items()):
                        if pf.cancel():
                            pending.pop(pf)
                            rep.event("cancelled", i=pj[0], path=pj[1])
                    continue
                except Exception as e:
                    fails += 1
                    rep.event("error", i=i, path=f, message=str(e))
                    rep.text(f"ERRORE  {f}: {e}", err=True)
                    continue
                if not cancelled:
                    finish_ok(i, f, out, size, res)
            if cancelled:
                # aspetta che i file gia' in corso finiscano di rimuovere i loro .partial
                if pending:
                    wait(pending)
                    for fut in pending:
                        try:
                            fut.result()
                        except BaseException:
                            pass
                    pending.clear()
                break
    if cancelled:
        return 3
    if tot_in:
        rep.text(f"Totale: {tot_in/1e9:.2f} GB -> {tot_out/1e9:.2f} GB ({100*tot_out/tot_in-100:+.1f}%)")
    rep.event("summary", ok=ok, failed=fails, skipped=skipped, in_bytes=tot_in, out_bytes=tot_out)
    return 1 if fails else 0


def cmd_restore(args, rep):
    plan = []
    for f in expand(args.inputs, {".rawa"}, not args.no_recursive, args.out):
        try:
            man = read_manifest(f)
            name = restored_name(man, f)
        except Exception:
            man, name = None, os.path.splitext(os.path.basename(f))[0] + ".dng"   # l'errore emergera' alla decodifica
        od = out_dir_for(f, args.inputs, args.out, args.keep_tree)
        plan.append((f, od, os.path.join(od, name), man))
    clash = clashes([(f, out) for f, _, out, _ in plan])
    if clash:
        rep.fatal("stesso file di destinazione per " + "; ".join(", ".join(g) for g in clash)
                  + ". Usa --keep-tree: nessun file elaborato.")
        return 2
    sizes = [os.path.getsize(f) for f, _, _, _ in plan]
    rep.event("start", cmd="restore", total=len(plan), bytes=sum(sizes))
    ok = fails = skipped = 0
    for i, ((f, od, out, man), size) in enumerate(zip(plan, sizes)):
        if _STOP.is_set():
            rep.event("stopped", remaining=len(plan) - i)
            break
        target = restore_target(od, os.path.basename(out))
        if args.skip_existing and target != out:
            # out esiste: e' un ripristino precedente, a meno che sia l'originale stesso (ripristino nella cartella
            # degli originali): in quel caso conta come gia' ripristinato se esiste gia' un NOME_d/NOME_dN
            done = out if not is_original(out, man) else existing_restore(od, os.path.basename(out))
            if done is not None:
                skipped += 1
                rep.event("skip", i=i, path=f, out=done, bytes=size)
                rep.text(f"SALTATO  {f}: {done} gia' presente")
                continue
        rep.event("file", i=i, path=f, bytes=size)
        report = rep.for_file(i)
        if target != out:
            report("warning", message=f"{out} esiste gia': ripristinato come {os.path.basename(target)}")
        t0 = datetime.datetime.now()
        try:
            out, man = restore_one(f, od, args.jobs, report, name=os.path.basename(target))
        except Cancelled:
            rep.event("cancelled", i=i, path=f)
            rep.text("Interrotto.", err=True)
            return 3
        except Exception as e:
            fails += 1
            rep.event("error", i=i, path=f, message=str(e))
            rep.text(f"ERRORE  {f}: {e}", err=True)
            continue
        ok += 1
        rep.event("done", i=i, path=f, out=out, in_bytes=size, out_bytes=os.path.getsize(out),
                  seconds=round((datetime.datetime.now() - t0).total_seconds(), 1))
        rep.text(f"OK  {f} -> {out}")
    rep.event("summary", ok=ok, failed=fails, skipped=skipped)
    return 1 if fails else 0


def cmd_verify(args, rep):
    files = list(expand(args.inputs, {".rawa"}, not args.no_recursive))
    rep.event("start", cmd="verify", total=len(files), bytes=sum(os.path.getsize(f) for f in files))
    ok = fails = 0
    for i, f in enumerate(files):
        if _STOP.is_set():
            rep.event("stopped", remaining=len(files) - i)
            break
        rep.event("file", i=i, path=f, bytes=os.path.getsize(f))
        try:
            stage(rep.for_file(i), "verify")
            man = verify_one(f, args.jobs, quiet=rep.json)
        except Cancelled:
            rep.event("cancelled", i=i, path=f)
            return 3
        except Exception as e:
            fails += 1
            rep.event("error", i=i, path=f, message=str(e))
            rep.text(f"ERRORE  {f}: {e}", err=True)
            continue
        ok += 1
        rep.event("done", i=i, path=f, mode=man["mode"], codec=man["payload"].get("codec", "licmt"))
    rep.event("summary", ok=ok, failed=fails, skipped=0)
    return 1 if fails else 0


def main():
    for s in (sys.stdout, sys.stderr):                       # mai un crash per un carattere non stampabile
        if s is not None and hasattr(s, "reconfigure"):
            s.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Archiviazione compatta di RAW (ripristino in DNG) e TIFF (lossless)")
    ap.add_argument("--version", action="version",
                    version=f"rawarch {__version__} (formati archivio 1-{FORMAT_VERSION})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("archive"); a.add_argument("inputs", nargs="+"); a.add_argument("-o", "--out", required=True)
    a.add_argument("--mode", choices=list(MODES), default="lossless",
                   help="q025/q050/q100 solo per i RAW: i TIFF sono sempre lossless")
    a.add_argument("--no-dither", action="store_true",
                   help="non applica il dithering sottrattivo nelle modalita' q (predefinito: attivo)")
    a.add_argument("--codec", choices=CODECS, default=CODECS[0],
                   help="openzl: veloce, richiede zli (predefinito); licmt: compressione massima, lento, sperimentale, "
                        "solo RAW (i TIFF usano sempre openzl)")
    a.add_argument("--no-verify", action="store_true", help="salta la verifica (SCONSIGLIATO)")
    a.add_argument("--thumbs", action="store_true", help="scrive accanto a ogni archivio una miniatura NOME.rawa.jpg")
    a.add_argument("--delete-originals", action="store_true",
                   help="elimina definitivamente ogni originale dopo che il suo archivio e' stato verificato "
                        "(niente Cestino: cancellazione irreversibile)")
    r = sub.add_parser("restore"); r.add_argument("inputs", nargs="+"); r.add_argument("-o", "--out", required=True)
    v = sub.add_parser("verify"); v.add_argument("inputs", nargs="+")
    i = sub.add_parser("info"); i.add_argument("archive")
    for p in (a, r):
        p.add_argument("--keep-tree", action="store_true", help="replica la struttura delle sottocartelle")
        p.add_argument("--skip-existing", action="store_true", help="restore: salta i file gia' ripristinati (per riprendere un lavoro). archive: "
                       "gia' predefinito, un archivio dello stesso file con le stesse impostazioni non viene rifatto")
    for p in (a, r, v):
        p.add_argument("--no-recursive", action="store_true", help="non entrare nelle sottocartelle")
        p.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1,
                       help="openzl in archive: file elaborati in parallelo; licmt: thread per file "
                            "(predefinito: tutti i core)")
        p.add_argument("--progress", choices=["text", "json"], default="text",
                       help="json: un evento per riga su stdout e comandi stop/cancel sullo stdin (usato dalla GUI)")
    args = ap.parse_args()
    if args.cmd == "archive" and args.delete_originals and args.no_verify:
        ap.error("--delete-originals richiede la verifica: non si puo' usare con --no-verify")
    if args.cmd == "info":
        print(json.dumps(read_manifest(args.archive), indent=1, ensure_ascii=False))
        sys.exit(0)
    rep = Reporter(args.progress == "json")
    if rep.json:
        threading.Thread(target=_control_loop, daemon=True).start()
    try:
        if args.cmd == "archive":
            codec_info(args.codec)                           # codec mancante: errore subito, non a ogni file
            code = cmd_archive(args, rep)
        elif args.cmd == "restore":
            code = cmd_restore(args, rep)
        else:
            code = cmd_verify(args, rep)
    except ToolError as e:
        rep.fatal(str(e))
        code = 2
    sys.exit(code)


if __name__ == "__main__":
    main()
