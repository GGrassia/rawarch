#!/usr/bin/env python3
"""
rawarch_bench - compression, speed and added noise of rawarch on a folder of real RAW files.

    python tools/rawarch_bench.py FOLDER [-o docs/bench] [--codecs openzl,licmt] [--modes lossless,q025,q050,q100]
                                  [--licmt-modes q100] [-j N] [--repeat N] [--no-recursive]

For each RAW file and each codec x mode it archives in process (rawarch.archive_one, no verification pass), decodes
(rawarch.decode_archive) and measures: archive size and reduction against the original file, archive time (all of
it: reading, noise fit, transform, encoding, writing), encoding time alone, decoding time, and for the q modes the
added error in sigma units, overall and per brightness band, as written in the manifest.

The added noise does not depend on the codec: quantization and dithering happen before it, and every codec stores the
quantized payload losslessly (the test suite checks byte identity). So the noise maps are made once per mode, from
the first codec that ran it, and the codecs differ only in size and speed.

Output in the -o folder (default docs/bench):
  results.json, results.csv   every number, with machine, thread count and tool versions;
  report.md                   tables and the summary, images referenced as img/...;
  img/reduction.png           reduction per file, codec and mode;
  img/speed.png               archive and decode throughput (MB of original per second);
  img/error_bands.png         added error per brightness band, with the limit of each mode;
  img/noise_<file>.png        map of the added error (RMS per block, in sigma) for each q mode, and its histogram;
  img/compare_<file>.png      original and restored side by side, developed in color (LibRaw, camera WB, sRGB),
                              on a detailed and a shadow crop at 100%, with the difference amplified.

--images-only skips archiving: it computes the restored pixels in process exactly as rawarch does (noise fit,
transform, dithering, inverse; the codecs store them losslessly) and makes only the noise maps and the comparisons,
updating OUT/results.json if present. Much faster than a full run.

Needs the rawarch dependencies, licmt and zli (as rawarch finds them), and matplotlib.
Lossless archives are checked to decode to the original pixels; a q mode that falls back to lossless is reported.
Timings depend on the machine: they are always reported with CPU and thread count, the median of --repeat runs.
"""
import argparse, csv, datetime, json, os, platform, re, shutil, statistics, sys, tempfile, time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import rawarch  # noqa: E402

LOSSY = ("q025", "q050", "q100")
MAP_VMAX = 0.5            # sigma, top of the noise-map color scale (q100 is about 0.29 sigma RMS)
HIST_EDGES = np.linspace(-1.0, 1.0, 201)
MODE_COLORS = {"q025": "#2a9d8f", "q050": "#e9c46a", "q100": "#e76f51"}
CODEC_COLORS = {"openzl": "#264653", "licmt": "#8d5fd3"}


def log(msg):
    print(f"[bench {datetime.datetime.now():%H:%M:%S}] {msg}", flush=True)


def slug(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)


def cpu_name():
    if sys.platform == "win32":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    if os.path.exists("/proc/cpuinfo"):
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def read_original(path):
    import rawpy
    with rawpy.imread(path) as rp:
        s = rp.sizes
        return {"raw": rp.raw_image.copy(), "vis": (int(s.top_margin), int(s.left_margin), int(s.height), int(s.width)),
                "pattern": rp.raw_pattern.tolist(), "desc": list(rp.color_desc), "black": [int(b) for b in rp.black_level_per_channel],
                "white": int(rp.white_level), "flip": int(s.flip), "cfa": rp.raw_pattern.shape[0]}


def orient(a, flip):
    """Display orientation (LibRaw flip: 3 = 180, 5 = 90 counter-clockwise, 6 = 90 clockwise)."""
    return {3: np.rot90(a, 2), 5: np.rot90(a, 1), 6: np.rot90(a, -1)}.get(flip, a)


def timed_archive(path, td, codec, mode, jobs):
    """archive_one without verification; returns (archive path, manifest, total s, encode s)."""
    marks = {}
    def report(event, **kw):
        if event == "stage":
            marks[kw["stage"]] = time.perf_counter()
    name = f"{codec}_{mode}.rawa"
    p = os.path.join(td, name)
    if os.path.exists(p):
        os.remove(p)
    t0 = time.perf_counter()
    rawarch.archive_one(path, td, mode, jobs, verify=False, codec=codec, report=report, name=name)
    total = time.perf_counter() - t0
    encode = marks.get("write", t0 + total) - marks.get("encode", t0)
    return p, rawarch.read_manifest(p), total, encode


def timed_decode(p, jobs):
    t0 = time.perf_counter()
    man, _, _, raw = rawarch.decode_archive(p, jobs)
    return raw, time.perf_counter() - t0


def error_stats(orig, dec, o, lossy, block):
    """Added error (dec - orig) / sigma(S) on the visible area: RMS per block x block cell, the histogram, and the
    mean signal per cell (to find a shadow crop). Rows in chunks, as rawarch does, to bound memory."""
    vt, vl, vh, vw = o["vis"]
    g, r = lossy["g"], lossy["r"]
    nby, nbx = vh // block, vw // block
    rms = np.zeros((nby, nbx)); sig = np.zeros((nby, nbx))
    hist = np.zeros(len(HIST_EDGES) - 1, dtype=np.int64)
    for by0 in range(0, nby, max(1, rawarch.CHUNK // block)):
        by1 = min(nby, by0 + max(1, rawarch.CHUNK // block))
        r0, r1 = by0 * block, by1 * block
        a = orig[vt + r0:vt + r1, vl:vl + nbx * block].astype(np.float64)
        S = a - rawarch.black_map((vh, vw), 0, 0, o["pattern"], o["black"], r0, r1)[:, :nbx * block]
        e = (dec[vt + r0:vt + r1, vl:vl + nbx * block].astype(np.float64) - a) / np.sqrt(g * np.clip(S, 0, None) + r)
        hist += np.histogram(np.clip(e, HIST_EDGES[0], HIST_EDGES[-1] - 1e-9), HIST_EDGES)[0]
        cells = lambda x: x.reshape(by1 - by0, block, nbx, block).mean(axis=(1, 3))
        rms[by0:by1] = np.sqrt(cells(e * e)); sig[by0:by1] = cells(S)
    return rms, hist, sig


def block_stats(o, block):
    """Mean and standard deviation of the signal above black in each block x block cell of the visible area."""
    vt, vl, vh, vw = o["vis"]
    nby, nbx = vh // block, vw // block
    mean, std = np.zeros((nby, nbx)), np.zeros((nby, nbx))
    step = max(1, rawarch.CHUNK // block)
    for by0 in range(0, nby, step):
        by1 = min(nby, by0 + step)
        r0, r1 = by0 * block, by1 * block
        S = (o["raw"][vt + r0:vt + r1, vl:vl + nbx * block].astype(np.float64)
             - rawarch.black_map((vh, vw), 0, 0, o["pattern"], o["black"], r0, r1)[:, :nbx * block])
        c = S.reshape(by1 - by0, block, nbx, block)
        mean[by0:by1], std[by0:by1] = c.mean(axis=(1, 3)), c.std(axis=(1, 3))
    return mean, std


def pick_boxes(o, size):
    """Two crops of size x size (top, left in the visible area): "detail", the most textured cell among the mid tones,
    and "shadows", a dark but not black cell (10th percentile of the cells above 0.2% of the range)."""
    mean, std = block_stats(o, size)
    rng = o["white"] - max(o["black"])
    ok = (mean > 0.002 * rng) & (mean < 0.6 * rng)
    if not ok.any():
        ok = np.ones_like(mean, dtype=bool)
    lo, hi = np.percentile(mean[ok], [40, 95])
    mid = ok & (mean >= lo) & (mean <= hi)
    detail = np.unravel_index(np.argmax(np.where(mid if mid.any() else ok, std, -1)), mean.shape)
    target = np.percentile(mean[ok], 10)
    shadow = np.unravel_index(np.argmin(np.where(ok, np.abs(mean - target), np.inf)), mean.shape)
    return {"detail": (int(detail[0] * size), int(detail[1] * size), size),
            "shadows": (int(shadow[0] * size), int(shadow[1] * size), size)}


def render(path, pixels, boxes, o, thumb=False):
    """Develop pixels (full sensor array) with LibRaw as the original file would be: camera white balance, sRGB,
    linear 16 bit, no automatic brightening, sensor orientation. Returns {box: float crop} and a small thumbnail."""
    import rawpy
    vt, vl, vh, vw = o["vis"]
    with rawpy.imread(path) as rp:
        rp.raw_image[...] = pixels
        rgb = rp.postprocess(use_camera_wb=True, no_auto_bright=True, gamma=(1, 1), output_bps=16, user_flip=0,
                             output_color=rawpy.ColorSpace.sRGB)
    if rgb.shape[:2] != (vh, vw):
        raise RuntimeError(f"developed image {rgb.shape[:2]} is not the visible area {(vh, vw)}")
    crops = {k: rgb[y:y + s, x:x + s].astype(np.float32) / 65535 for k, (y, x, s) in boxes.items()}
    small = None
    if thumb:
        k = max(1, max(vh, vw) // 900)
        small = rgb[::k, ::k].astype(np.float32) / 65535
    return crops, small


def srgb(x):
    x = np.clip(x, 0, 1)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def exposure(img, target=0.9, pct=99.5):
    """Display gain that brings the pct percentile of img to target (the same gain is used for every version)."""
    return target / max(float(np.percentile(img.max(axis=2), pct)), 1e-6)


def restored_pixels(path, o, modes):
    """What restoring each q mode gives, computed in process exactly as archive_one does (noise fit, transform with
    dithering, inverse), without encoding: the codecs store this losslessly. Yields (mode, pixels, params, error,
    bands, fallback reason or None)."""
    vt, vl, vh, vw = o["vis"]
    try:
        g, r, _ = rawarch.fit_noise(o["raw"][vt:vt + vh, vl:vl + vw], o["pattern"], o["desc"], o["black"], o["white"])
    except ValueError as e:
        for m in modes:
            yield m, o["raw"], None, None, None, f"noise fit failed ({e})"
        return
    seed = rawarch.dither_seed_from_sha256(rawarch.sha256_file(path))
    for m in modes:
        payload, params = rawarch.lossy_forward_v2(o["raw"], vt, vl, o["pattern"], o["black"], o["white"], g, r,
                                                   rawarch.MODES[m], dither_seed=seed)
        final = rawarch.lossy_inverse_v2(payload, vt, vl, o["pattern"], o["black"], o["white"], params, o["raw"].shape[1])
        del payload
        err, bands = rawarch.added_error(o["raw"][vt:vt + vh, vl:vl + vw], final[vt:vt + vh, vl:vl + vw], 0, 0,
                                         o["pattern"], o["black"], g, r)
        worst = rawarch.worst_band(bands)
        if worst and worst[1] > rawarch.LOSSY_LIMITS[m]:
            yield m, o["raw"], None, None, bands, f"error {worst[1]:.3f} sigma in band {worst[0]} over the limit"
        else:
            yield m, final, params, err, bands, None


def images_file(path, args, img_dir):
    """--images-only: noise map and side-by-side comparison of one file, without archiving (no sizes, no times)."""
    log(f"{os.path.basename(path)}: reading")
    o = read_original(path)
    vt, vl, vh, vw = o["vis"]
    block = max(16, (max(vh, vw) // 300) // o["cfa"] * o["cfa"])
    boxes = pick_boxes(o, min(args.crop, vh, vw) // o["cfa"] * o["cfa"])
    rec = {"file": os.path.basename(path), "camera": camera(path), "cfa": "X-Trans 6x6" if o["cfa"] == 6 else "Bayer 2x2",
           "noise": {}, "bands": {}}
    orig, thumb = render(path, o["raw"], boxes, o, thumb=True)
    maps, versions = {}, {}
    for m, px, params, err, bands, fb in restored_pixels(path, o, [m for m in args.modes if m != "lossless"]):
        rec["bands"][m] = {"error_by_band": bands, "added_error_sigma": err and round(err, 4), "fallback": fb}
        if fb:
            log(f"  {m}: FALLBACK to lossless ({fb})")
            continue
        rms, hist, _ = error_stats(o["raw"], px, o, params, block)
        maps[m] = rms
        rec["noise"][m] = {"hist": hist.tolist(), "map_block": block, "map_p99": round(float(np.percentile(rms, 99)), 4)}
        versions[m] = (render(path, px, boxes, o)[0], err)
        log(f"  {m}: added error {err:.3f} sigma")
        del px
    if maps:
        rec["noise_png"] = plot_noise(rec, maps, o, img_dir)
    rec["compare_png"] = plot_compare(rec, orig, thumb, versions, boxes, o, img_dir)
    return rec


def bench_file(path, args, td, img_dir):
    log(f"{os.path.basename(path)}: reading")
    o = read_original(path)
    vt, vl, vh, vw = o["vis"]
    size = os.path.getsize(path)
    block = max(16, (max(vh, vw) // 300) // o["cfa"] * o["cfa"])
    boxes = pick_boxes(o, min(args.crop, vh, vw) // o["cfa"] * o["cfa"])
    orig, thumb = render(path, o["raw"], boxes, o, thumb=True)
    rec = {"file": os.path.basename(path), "bytes": size, "megapixels": round(vh * vw / 1e6, 1),
           "cfa": "X-Trans 6x6" if o["cfa"] == 6 else "Bayer 2x2", "runs": [], "noise": {}}
    plan = [(c, m) for c in args.codecs for m in (args.licmt_modes if c == "licmt" else args.modes)]
    maps, versions = {}, {}
    for codec, mode in plan:
        totals, encodes, decodes = [], [], []
        for rep in range(args.repeat):
            p, man, total, enc = timed_archive(path, td, codec, mode, args.jobs)
            dec, dt = timed_decode(p, args.jobs)
            totals.append(total); encodes.append(enc); decodes.append(dt)
            if rep == 0:
                out_bytes = os.path.getsize(p)
                if man["mode"] == "lossless" and not np.array_equal(dec, o["raw"]):
                    raise RuntimeError(f"{path}: {codec} {mode} lossless does not decode to the original pixels")
                if man["mode"] != "lossless" and mode not in maps:
                    rms, hist, _ = error_stats(o["raw"], dec, o, man["lossy"], block)
                    maps[mode] = rms
                    rec["noise"][mode] = {"hist": hist.tolist(), "map_block": block,
                                          "map_p99": round(float(np.percentile(rms, 99)), 4)}
                    versions[mode] = (render(path, dec, boxes, o)[0], man["lossy"]["added_error_sigma"])
            del dec
            os.remove(p)
        lossy = man.get("lossy") or {}
        worst = rawarch.worst_band(lossy["error_by_band"]) if lossy else None
        run = {"codec": codec, "mode": mode, "stored_mode": man["mode"], "fallback": (man.get("fallback") or {}).get("reason"),
               "bytes": out_bytes, "reduction_pct": round(100 * (1 - out_bytes / size), 2),
               "archive_s": round(statistics.median(totals), 3), "encode_s": round(statistics.median(encodes), 3),
               "decode_s": round(statistics.median(decodes), 3),
               "added_error_sigma": lossy.get("added_error_sigma"), "error_by_band": lossy.get("error_by_band"),
               "worst_band": worst and {"band": worst[0], "rms_sigma": worst[1]}}
        rec["runs"].append(run)
        log(f"  {codec:6} {mode:8} {out_bytes / 1e6:7.1f} MB ({-run['reduction_pct']:+.1f}%)  archive {run['archive_s']:.1f} s"
            f" (encode {run['encode_s']:.1f} s)  decode {run['decode_s']:.1f} s"
            + (f"  error {run['added_error_sigma']:.3f} sigma" if lossy else "")
            + (f"  FALLBACK: {run['fallback']}" if run["fallback"] else ""))
    rec["camera"] = camera(path)
    if maps:
        rec["noise_png"] = plot_noise(rec, maps, o, img_dir)
    rec["compare_png"] = plot_compare(rec, orig, thumb, versions, boxes, o, img_dir)
    return rec


def camera(path):
    try:
        _, _, core = rawarch.extract_metadata(path)            # only make, model and ISO go in the report
        make, model = str(core.get("Make", "")).strip(), str(core.get("Model", "")).strip()
        if make and model.lower().startswith(make.split()[0].lower()):
            make = ""                                        # "NIKON CORPORATION" + "NIKON D750" -> "NIKON D750"
        name = " ".join(x for x in (make, model) if x)
        iso = core.get("ISO")
        return name + (f", ISO {iso}" if iso else "")
    except Exception:
        return ""


# ------------------------------------------------------------------------------------------------------------ plots
def plt_setup():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"figure.dpi": 110, "savefig.dpi": 110, "font.size": 9, "axes.spines.top": False,
                         "axes.spines.right": False})
    return plt


def plot_noise(rec, maps, o, img_dir):
    plt = plt_setup()
    modes = [m for m in LOSSY if m in maps]
    fig, axs = plt.subplots(1, len(modes) + 1, figsize=(4.2 * (len(modes) + 1), 3.6),
                            gridspec_kw={"width_ratios": [1] * len(modes) + [1.1]})
    for ax, m in zip(axs, modes):
        im = ax.imshow(orient(maps[m], o["flip"]), cmap="magma", vmin=0, vmax=MAP_VMAX, interpolation="nearest")
        ax.set_title(m)
        ax.set_xticks([]); ax.set_yticks([])
    fig.colorbar(im, ax=list(axs[:len(modes)]), shrink=0.8,
                 label=f"added error, RMS per {rec['noise'][modes[0]]['map_block']} px block (σ)")
    ax = axs[-1]
    centers = (HIST_EDGES[:-1] + HIST_EDGES[1:]) / 2
    for m in modes:
        h = np.array(rec["noise"][m]["hist"], dtype=np.float64)
        ax.plot(centers, h / h.sum() / (HIST_EDGES[1] - HIST_EDGES[0]), color=MODE_COLORS[m], label=m)
        k = rawarch.MODES[m]
        ax.axvline(-k / 2, color=MODE_COLORS[m], ls=":", lw=0.8); ax.axvline(k / 2, color=MODE_COLORS[m], ls=":", lw=0.8)
    ax.set_xlabel("added error per pixel (σ)"); ax.set_ylabel("density"); ax.set_title("error distribution (dotted: ±k/2)")
    ax.legend(frameon=False)
    fig.suptitle(f"{rec['file']} — {rec['camera']} — {rec['cfa']}: map of the added error (saturated areas: none)",
                 fontsize=10)
    name = f"noise_{slug(os.path.splitext(rec['file'])[0])}.png"
    fig.savefig(os.path.join(img_dir, name), bbox_inches="tight"); plt.close(fig)
    return "img/" + name


def plot_compare(rec, orig, thumb, versions, boxes, o, img_dir):
    """Side by side, developed in color: the whole picture with the two crops marked, then for each crop the original,
    every restored q mode and the q100 (or last) difference amplified. Same development and display gain for all."""
    plt = plt_setup()
    from matplotlib.patches import Rectangle
    modes = [m for m in LOSSY if m in versions]
    ncol = 1 + 1 + len(modes) + (1 if modes else 0)
    fig = plt.figure(figsize=(3.3 * ncol, 3.5 * len(boxes)))
    gs = fig.add_gridspec(len(boxes), ncol, wspace=0.04, hspace=0.18)
    k = thumb.shape[0] / o["vis"][2]
    ax = fig.add_subplot(gs[:, 0])
    ax.imshow(orient(srgb(thumb * exposure(thumb)), o["flip"]))
    th, tw = thumb.shape[:2]
    for name, (y, x, s) in boxes.items():
        # box in thumbnail coordinates, then into the displayed orientation
        y0, x0, ss = y * k, x * k, s * k
        f = o["flip"]
        if f == 3:
            y0, x0 = th - y0 - ss, tw - x0 - ss
        elif f == 5:
            y0, x0 = tw - x0 - ss, y0
        elif f == 6:
            y0, x0 = x0, th - y0 - ss
        ax.add_patch(Rectangle((x0, y0), ss, ss, fill=False, ec="#ffd166", lw=1.5))
        ax.text(x0, y0 - 4, name, color="#ffd166", fontsize=8, va="bottom")
    ax.set_title("whole picture"); ax.axis("off")
    diff_mode = modes[-1] if modes else None
    for row, (name, (y, x, s)) in enumerate(boxes.items()):
        gain = exposure(orig[name])
        ev = np.log2(gain)
        show = lambda img: orient(srgb(img * gain), o["flip"])
        panels = [("original", show(orig[name]))]
        for m in modes:
            crops, err = versions[m]
            panels.append((f"{m} (added {err:.2f} σ)", show(crops[name])))
        if diff_mode:
            d = srgb(versions[diff_mode][0][name] * gain) - srgb(orig[name] * gain)
            panels.append((f"{diff_mode} − original, ×4", orient(np.clip(0.5 + 4 * d, 0, 1), o["flip"])))
        for col, (title, img) in enumerate(panels, start=1):
            a = fig.add_subplot(gs[row, col])
            a.imshow(img, interpolation="nearest")
            a.set_xticks([]); a.set_yticks([])
            a.set_title(title, fontsize=8)
            if col == 1:
                a.set_ylabel(f"{name}, {s}x{s} px\ndisplay {ev:+.1f} EV", fontsize=8)
    fig.suptitle(f"{rec['file']} — {rec['camera']}: original and restored, developed with LibRaw (camera WB, sRGB)",
                 fontsize=10)
    name = f"compare_{slug(os.path.splitext(rec['file'])[0])}.png"
    fig.savefig(os.path.join(img_dir, name), bbox_inches="tight"); plt.close(fig)
    return "img/" + name


def combos(results):
    seen = []
    for rec in results:
        for r in rec["runs"]:
            if (r["codec"], r["mode"]) not in seen:
                seen.append((r["codec"], r["mode"]))
    return seen


def run_of(rec, codec, mode):
    return next((r for r in rec["runs"] if r["codec"] == codec and r["mode"] == mode), None)


def plot_summary(results, img_dir):
    plt = plt_setup()
    cm = combos(results)
    labels = [os.path.splitext(r["file"])[0] for r in results] + ["ALL (bytes)"]
    x = np.arange(len(labels)); w = 0.8 / len(cm)
    fig, ax = plt.subplots(figsize=(max(7, 1.4 * len(labels)), 4))
    for i, (c, m) in enumerate(cm):
        vals = [(run_of(rec, c, m) or {}).get("reduction_pct", np.nan) for rec in results] + [total_reduction(results, c, m)]
        hatch = "//" if c == "licmt" else None
        bars = ax.bar(x - 0.4 + w * (i + 0.5), vals, w, label=f"{c} {m}", hatch=hatch,
                      color=MODE_COLORS.get(m, "#9aa5ad"), edgecolor=CODEC_COLORS[c], linewidth=0.8)
        ax.bar_label(bars, fmt="%.0f", fontsize=6, padding=1)
    ax.set_xticks(x, labels, rotation=20, ha="right"); ax.set_ylabel("size reduction vs original file (%)")
    ax.set_title("Size reduction (higher is better)", pad=24)
    ax.legend(frameon=False, ncol=len(cm), fontsize=7, loc="lower center", bbox_to_anchor=(0.5, 1.0))
    fig.savefig(os.path.join(img_dir, "reduction.png"), bbox_inches="tight"); plt.close(fig)

    fig, axs = plt.subplots(1, 2, figsize=(max(9, 2.2 * len(cm)), 3.8))
    for ax, key, title in ((axs[0], "archive_s", "archive (read, transform, encode, write)"), (axs[1], "decode_s", "decode")):
        for i, (c, m) in enumerate(cm):
            v = [rec["bytes"] / 1e6 / r[key] for rec in results if (r := run_of(rec, c, m))]
            ax.bar(i, statistics.median(v) if v else 0, color=MODE_COLORS.get(m, "#9aa5ad"), edgecolor=CODEC_COLORS[c],
                   hatch="//" if c == "licmt" else None)
            ax.scatter([i] * len(v), v, color="k", s=6, zorder=3)
        ax.set_xticks(range(len(cm)), [f"{c}\n{m}" for c, m in cm], fontsize=7)
        ax.set_ylabel("MB of original per second"); ax.set_title(f"{title}: median, dots = files")
    fig.savefig(os.path.join(img_dir, "speed.png"), bbox_inches="tight"); plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 3.8))
    bands = list(rawarch.ERROR_BANDS)
    for m in LOSSY:
        first = True
        for rec in results:
            r = next((r for r in rec["runs"] if r["mode"] == m and r["error_by_band"]), None)
            if not r:
                continue
            ys = [r["error_by_band"][b]["rms_sigma"] if r["error_by_band"][b]["share"] >= rawarch.BAND_MIN_SHARE else np.nan
                  for b in bands]
            ax.plot(bands, ys, "o-", color=MODE_COLORS[m], alpha=0.7, ms=3, label=m if first else None); first = False
        if not first:
            ax.axhline(rawarch.LOSSY_LIMITS[m], color=MODE_COLORS[m], ls="--", lw=0.8)
    ax.set_xlabel("signal above black (DN)"); ax.set_ylabel("added error, RMS (σ)")
    ax.set_title("Added error per brightness band, one line per file (dashed: limit)"); ax.legend(frameon=False)
    fig.savefig(os.path.join(img_dir, "error_bands.png"), bbox_inches="tight"); plt.close(fig)


def total_reduction(results, codec, mode):
    rs = [(rec["bytes"], r["bytes"]) for rec in results if (r := run_of(rec, codec, mode))]
    return round(100 * (1 - sum(b for _, b in rs) / sum(a for a, _ in rs)), 2) if rs else np.nan


# ----------------------------------------------------------------------------------------------------------- report
def write_report(results, info, out):
    cm = combos(results)
    L = [f"# rawarch benchmark", "",
         f"rawarch {info['rawarch']}, {info['codecs_versions']}. {info['cpu']}, {info['threads']} threads, "
         f"{info['os']}, Python {info['python']}. {len(results)} files, {info['date']}. "
         f"Times are the median of {info['repeat']} run(s); archive time includes reading the RAW, noise fit, "
         "transform, encoding and writing, without the verification pass; decode time is the decoding of the archive "
         "back to raw pixels (without writing the DNG).", "",
         "## Summary", "",
         "| codec | mode | total reduction | mean per file | archive (median) | encode (median) | decode (median) | worst band error (max over files) |",
         "|---|---|---:|---:|---:|---:|---:|---:|"]
    for c, m in cm:
        rs = [r for rec in results if (r := run_of(rec, c, m))]
        worst = [r["worst_band"]["rms_sigma"] for r in rs if r["worst_band"]]
        L.append(f"| {c} | {m} | {total_reduction(results, c, m):.1f}% | {statistics.mean(r['reduction_pct'] for r in rs):.1f}% "
                 f"| {statistics.median(r['archive_s'] for r in rs):.1f} s | {statistics.median(r['encode_s'] for r in rs):.1f} s "
                 f"| {statistics.median(r['decode_s'] for r in rs):.1f} s | {f'{max(worst):.3f} σ' if worst else '—'} |")
    L += ["", "![size reduction](img/reduction.png)", "", "![speed](img/speed.png)", "",
          "![added error per band](img/error_bands.png)", "", "## Per file", ""]
    for rec in results:
        L += [f"### {rec['file']}", "",
              f"{rec['camera']} — {rec['cfa']}, {rec['megapixels']} MP, {rec['bytes'] / 1e6:.1f} MB.", "",
              "| codec | mode | size | reduction | archive | encode | decode | added error | worst band |",
              "|---|---|---:|---:|---:|---:|---:|---:|---|"]
        for r in rec["runs"]:
            err = f"{r['added_error_sigma']:.3f} σ" if r["added_error_sigma"] is not None else ("fallback to lossless" if r["fallback"] else "0")
            wb = f"{r['worst_band']['band']} DN: {r['worst_band']['rms_sigma']:.3f} σ" if r["worst_band"] else "—"
            L.append(f"| {r['codec']} | {r['mode']} | {r['bytes'] / 1e6:.1f} MB | {r['reduction_pct']:.1f}% | {r['archive_s']:.1f} s "
                     f"| {r['encode_s']:.1f} s | {r['decode_s']:.1f} s | {err} | {wb} |")
        sent = []
        for m in LOSSY + ("lossless",):
            here = [r for r in rec["runs"] if r["mode"] == m]
            if len(here) > 1:
                sent.append(f"at {m} " + " and ".join(f"{r['codec']} reduces by {r['reduction_pct']:.1f}% in {r['archive_s']:.1f} s"
                                                     for r in here))
        if sent:
            L += ["", "; ".join(sent).capitalize() + "."]
        if rec.get("noise_png"):
            L += ["", f"![added noise]({rec['noise_png']})"]
        if rec.get("compare_png"):
            L += ["", f"![original and restored]({rec['compare_png']})"]
        L.append("")
    with open(os.path.join(out, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))


def write_csv(results, out):
    with open(os.path.join(out, "results.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "camera", "cfa", "megapixels", "original_bytes", "codec", "mode", "stored_mode", "bytes",
                    "reduction_pct", "archive_s", "encode_s", "decode_s", "added_error_sigma", "worst_band",
                    "worst_band_sigma", "fallback"])
        for rec in results:
            for r in rec["runs"]:
                wb = r["worst_band"] or {}
                w.writerow([rec["file"], rec["camera"], rec["cfa"], rec["megapixels"], rec["bytes"], r["codec"], r["mode"],
                            r["stored_mode"], r["bytes"], r["reduction_pct"], r["archive_s"], r["encode_s"], r["decode_s"],
                            r["added_error_sigma"], wb.get("band"), wb.get("rms_sigma"), r["fallback"] or ""])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip(), formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?")
    ap.add_argument("-o", "--out", default=os.path.join(os.path.dirname(HERE), "docs", "bench"))
    ap.add_argument("--codecs", default="openzl,licmt")
    ap.add_argument("--modes", default="lossless,q025,q050,q100")
    ap.add_argument("--licmt-modes", default=None, help="modes for licmt (default: --modes), e.g. q100 to save time")
    ap.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 4)
    ap.add_argument("--repeat", type=int, default=1, help="runs per codec and mode; times are the median")
    ap.add_argument("--crop", type=int, default=320, help="side of the comparison crops in pixels")
    ap.add_argument("--images-only", action="store_true",
                    help="no archiving: only the noise maps and comparisons (fast); updates OUT/results.json if present")
    ap.add_argument("--no-recursive", action="store_true")
    ap.add_argument("--report-only", action="store_true",
                    help="no measuring: rebuild report, CSV and summary plots from OUT/results.json (folder is ignored)")
    args = ap.parse_args()
    if args.report_only:
        with open(os.path.join(args.out, "results.json"), encoding="utf-8") as f:
            d = json.load(f)
        finish(d["files"], d["info"], args.out)
        return
    if not args.folder:
        ap.error("FOLDER is required (except with --report-only)")
    args.codecs = [c for c in args.codecs.split(",") if c]
    args.modes = [m for m in args.modes.split(",") if m]
    args.licmt_modes = [m for m in args.licmt_modes.split(",") if m] if args.licmt_modes else args.modes
    for m in args.modes + args.licmt_modes:
        if m not in rawarch.MODES:
            ap.error(f"unknown mode {m}")
    for c in args.codecs:
        if c not in rawarch.CODECS:
            ap.error(f"unknown codec {c}")
    files = sorted(rawarch.expand([args.folder], rawarch.RAW_EXT, not args.no_recursive), key=str.lower)
    if not files:
        ap.error(f"no RAW files in {args.folder}")
    if args.images_only:
        return images_only(files, args)
    versions = []
    if "openzl" in args.codecs:
        versions.append(f"zli {rawarch.zli_info()['version']}")
    if "licmt" in args.codecs:
        versions.append(f"licmt {rawarch.licmt_info()['version']}")
    info = {"rawarch": rawarch.__version__, "codecs_versions": ", ".join(versions), "cpu": cpu_name(),
            "threads": args.jobs, "os": f"{platform.system()} {platform.release()}", "python": platform.python_version(),
            "repeat": args.repeat, "date": datetime.date.today().isoformat()}
    img_dir = os.path.join(args.out, "img")
    os.makedirs(img_dir, exist_ok=True)
    log(f"{len(files)} files, codecs {args.codecs}, modes {args.modes} (licmt: {args.licmt_modes}), -j {args.jobs}")
    results = []
    with tempfile.TemporaryDirectory(prefix="rawarch-bench-") as td:
        for f in files:
            try:
                results.append(bench_file(f, args, td, img_dir))
                save_json(results, info, args.out)          # after every file: a late failure loses nothing
            except Exception as e:
                log(f"  SKIPPED {os.path.basename(f)}: {e}")
    if not results:
        sys.exit("no file could be measured")
    finish(results, info, args.out)


def images_only(files, args):
    img_dir = os.path.join(args.out, "img")
    os.makedirs(img_dir, exist_ok=True)
    rj = os.path.join(args.out, "results.json")
    d = json.load(open(rj, encoding="utf-8")) if os.path.exists(rj) else None
    log(f"{len(files)} files, images only, modes {[m for m in args.modes if m != 'lossless']}")
    for f in files:
        try:
            rec = images_file(f, args, img_dir)
        except Exception as e:
            log(f"  SKIPPED {os.path.basename(f)}: {e}")
            continue
        for old in (d["files"] if d else []):
            if old["file"] == rec["file"]:
                old.pop("crop_png", None); old.pop("crop_at", None)
                old.update({k: rec[k] for k in ("noise", "noise_png", "compare_png") if k in rec})
                for run in old["runs"]:
                    b = rec["bands"].get(run["mode"])
                    if b and b["error_by_band"] and run["stored_mode"] != "lossless" and not b["fallback"]:
                        w = rawarch.worst_band(b["error_by_band"])
                        run["error_by_band"] = b["error_by_band"]
                        run["worst_band"] = w and {"band": w[0], "rms_sigma": w[1]}
    if d:
        finish(d["files"], d["info"], args.out)


def save_json(results, info, out):
    with open(os.path.join(out, "results.json"), "w", encoding="utf-8") as f:
        json.dump({"info": info, "files": results}, f, indent=1, ensure_ascii=False,
                  default=lambda o: o.item() if hasattr(o, "item") else str(o))


def finish(results, info, out):
    save_json(results, info, out)
    plot_summary(results, os.path.join(out, "img"))
    write_csv(results, out)
    write_report(results, info, out)
    log(f"done: {os.path.join(out, 'report.md')}")


if __name__ == "__main__":
    main()
