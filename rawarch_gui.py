#!/usr/bin/env python3
"""
rawarch GUI - compress camera RAW and TIFF files into .rawa archives and restore them (RAW to DNG, TIFF to TIFF).

The GUI never compresses anything itself: every job runs `rawarch.py ... --progress json` in a child process, which
reports one JSON event per line and accepts `stop` / `cancel` on stdin. A crash or a cancelled job cannot take the
window down, and the memory of each job goes back to the system when it ends.

    python rawarch_gui.py [FOLDER]          (or `rawarch-gui` after `pip install .[gui]`)
"""
import json, os, shutil, subprocess, sys, time
from collections import OrderedDict

from PySide6.QtCore import (QObject, QPoint, QProcess, QProcessEnvironment, QRect, QRunnable, QSettings, QSize, Qt,
                            QThreadPool, QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter, QPalette,
                           QPixmap, QShortcut)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QDialog, QFileDialog, QFormLayout, QFrame,
                               QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QLineEdit,
                               QListView, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStyle,
                               QSystemTrayIcon, QToolButton, QVBoxLayout, QWidget)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rawarch  # noqa: E402

ORG, APP = "rawarch", "rawarch-gui"
ICON = QSize(200, 134)
CODECS = {
    "openzl": ("OpenZL", "Fast: a few seconds per photo."),
    "licmt": ("licmt", "Maximum compression, experimental: minutes per photo. Best for overnight runs."),
}
MODES = {
    "lossless": ("Lossless", "Raw pixels kept bit for bit."),
    "q025": ("q025", "Rounds pixel values at 0.25 σ of the sensor noise (+0.5 % noise): not visible."),
    "q050": ("q050", "Rounds pixel values at 0.5 σ of the sensor noise (+1.9 % noise): very small files."),
    "q100": ("q100", "Rounds pixel values at 1.0 σ of the sensor noise (RMS ≈ 0.29 σ, dithered): maximum reduction."),
}
# Typical archive size / original size: averages from docs/bench/results.json and a 405-file Nikon D90 folder
# (openzl q025/q050/q100 sampled; licmt q100 on the whole folder). Real results depend a lot on camera, ISO and
# content (and on q100 falling back to q050): shown with "≈" only.
RATIO = {("openzl", "lossless"): 0.86, ("openzl", "q025"): 0.73, ("openzl", "q050"): 0.62, ("openzl", "q100"): 0.51,
         ("licmt", "lossless"): 0.80, ("licmt", "q025"): 0.56, ("licmt", "q050"): 0.44, ("licmt", "q100"): 0.38}
STAGES = {"read": "reading", "thumbnail": "thumbnail", "noise": "noise model", "encode": "compressing",
          "write": "writing", "verify": "verifying", "decode": "decoding"}
# Share of a file's time already spent when a stage starts: moves the bar during long files (licmt: minutes each).
STAGE_DONE = {"archive": {"read": 0.0, "thumbnail": 0.03, "noise": 0.05, "encode": 0.1, "write": 0.65, "verify": 0.67},
              "restore": {"decode": 0.0, "write": 0.85}, "verify": {"verify": 0.0}}
QSS = """
QLabel#section { font-weight: 600; font-size: 10.5pt; margin-top: 12px; }
QLabel#title { font-weight: 700; font-size: 13pt; }
QPushButton#primary, QPushButton#secondary { padding: 10px 16px; border-radius: 8px; font-weight: 600; font-size: 10.5pt; }
QPushButton#primary { background: palette(highlight); color: palette(highlighted-text); border: 1px solid palette(highlight); }
# palette(mid) is almost black in Fusion's dark theme: disabled labels need a fixed mid-grey to stay readable.
QPushButton#primary:disabled { background: palette(button); color: #8a8a8a; border: 1px solid palette(mid); }
QPushButton#secondary { background: palette(button); border: 1px solid palette(mid); }
QPushButton#secondary:disabled { color: #8a8a8a; }
QPushButton[segment="true"] { padding: 6px 8px; border: 1px solid palette(mid); border-radius: 0; background: palette(base); }
QPushButton[segment="true"]:checked { background: palette(highlight); color: palette(highlighted-text); border-color: palette(highlight); }
QPushButton[segment="true"]:disabled { color: #8a8a8a; }
QPushButton[pos="first"] { border-top-left-radius: 6px; border-bottom-left-radius: 6px; }
QPushButton[pos="last"] { border-top-right-radius: 6px; border-bottom-right-radius: 6px; }
QCheckBox#danger { color: #dc2626; }
QLabel#lossy { background: #f59e0b; color: #1c1917; border-radius: 4px; padding: 1px 6px; font-weight: 600; }
QLabel#banner { background: #fef3c7; color: #78350f; padding: 8px; border-radius: 6px; }
QFrame#progress { border-top: 1px solid palette(mid); }
"""


# ------------------------------------------------------------------ helpers
def human_bytes(n):
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.2f} TB"


def human_time(s):
    s = int(s)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {s % 3600 // 60:02d} min"


def est_seconds(codec, mode, n, jobs, total_bytes=0):
    # OpenZL: ~0.75 s/MB single core at q100 with verification (measured on D90 ~10 MB and 24-50 MP RAWs),
    # less for lossless/less quantized; -j files in parallel, effective concurrency saturates around 0.8*logical cores.
    # licmt already uses -j threads per file (~360 s / job).
    if codec == "openzl":
        per_mb = {"lossless": 0.35, "q025": 0.60, "q050": 0.68, "q100": 0.75}.get(mode, 0.75)
        eff = max(1.0, min(jobs, n, (os.cpu_count() or 1) * 0.8))
        return (total_bytes / 1_000_000) * per_mb / eff
    return n * 360.0 / max(1, min(jobs, 16))


def muted(label):
    pal = label.palette()
    pal.setColor(QPalette.ColorRole.WindowText, pal.color(QPalette.ColorRole.PlaceholderText))
    label.setPalette(pal)
    label.setWordWrap(True)
    return label


def child_command(args):
    """Program and arguments for a job. Single-file build: the same executable runs the CLI when given a command.
    From source: rawarch.py under pythonw on Windows, so that no console window pops up."""
    if getattr(sys, "frozen", False):
        return sys.executable, args
    exe = sys.executable
    if os.name == "nt":
        w = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if os.path.exists(w):
            exe = w
    return exe, ["-u", os.path.abspath(rawarch.__file__)] + args


def reveal(path):
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


def pil_to_qimage(img):
    img = img.convert("RGB")
    return QImage(img.tobytes(), img.width, img.height, 3 * img.width, QImage.Format.Format_RGB888).copy()


def load_preview(path, edge):
    """QImage of a RAW (its embedded preview), a TIFF (its pixels) or a .rawa (its .rawa.jpg sidecar); None if there
    is none."""
    if path.lower().endswith(".rawa"):
        img = QImage(path + ".jpg") if os.path.exists(path + ".jpg") else QImage()
        return None if img.isNull() else img
    if rawarch.is_tiff_source(path):
        return pil_to_qimage(rawarch.tiff_source_preview(path, edge))
    import rawpy
    with rawpy.imread(path) as rp:
        return pil_to_qimage(rawarch.preview_image(rp, edge))


def scan(folder, recursive):
    files = []
    for f in rawarch.expand([folder], rawarch.INPUT_EXT | {".rawa"}, recursive):
        try:
            files.append({"path": f, "size": os.path.getsize(f), "kind": "rawa" if f.lower().endswith(".rawa") else "raw",
                          "tiff": rawarch.is_tiff_source(f)})
        except OSError:
            pass
    return files


def file_info(path):
    """Rows for the viewer's side panel."""
    def num(v):
        v = v[0] if isinstance(v, list) and len(v) == 1 else v
        return v[0] / v[1] if isinstance(v, list) and len(v) == 2 and v[1] else float(v)
    rows = []
    if path.lower().endswith(".rawa"):
        man = rawarch.read_manifest(path)
        c = man.get("core_exif", {})
        o, P = man["original"], man["payload"]
        rows += [("Original", f"{o['name']} · {human_bytes(o['size'])}"),
                 ("Archive", f"{human_bytes(os.path.getsize(path))} ({100 * os.path.getsize(path) / o['size'] - 100:+.1f} %)"),
                 ("Mode", man["mode"] + (f" · added error {man['lossy']['added_error_sigma']:.3f} σ" if "lossy" in man else "")
                  + (f" · requested {man['fallback']['requested_mode']}" if "fallback" in man else "")),
                 ("Codec", f"{P.get('codec', 'licmt')} {P.get('codec_version', man['software'].get('licmt', ''))}"),
                 ("Created", man.get("created", "")), ("SHA-256", o["sha256"])]
    else:
        c = rawarch.extract_metadata(path)[2]
        rows.append(("File", human_bytes(os.path.getsize(path))))
    make, model = (str(c.get(k, "")).strip() for k in ("Make", "Model"))
    cam = model if model.lower().startswith(make.lower()) else f"{make} {model}".strip()   # "Canon" + "Canon EOS R5"
    expo = []
    try:
        t = num(c["ExposureTime"]); expo.append(f"1/{round(1 / t)} s" if 0 < t < 1 else f"{t:g} s")
    except Exception:
        pass
    try:
        expo.append(f"f/{num(c['FNumber']):.1f}".replace(".0", ""))
    except Exception:
        pass
    if "ISO" in c:
        expo.append(f"ISO {c['ISO'][0] if isinstance(c['ISO'], list) else c['ISO']}")
    try:
        expo.append(f"{num(c['FocalLength']):.0f} mm")
    except Exception:
        pass
    taken = str(c.get("DateTimeOriginal", "")).strip().replace(":", "-", 2)     # EXIF 2026:06:14 -> 2026-06-14
    rows = [("Camera", cam), ("Lens", str(c.get("LensModel", "")).strip()), ("Taken", taken),
            ("Exposure", " · ".join(expo))] + rows
    return [(k, v) for k, v in rows if v]


class Signals(QObject):
    result = Signal(object, object)                       # key, result (or the exception raised)


class Task(QRunnable):
    def __init__(self, fn, key, signals):
        super().__init__()
        self.fn, self.key, self.signals = fn, key, signals

    def run(self):
        try:
            out = self.fn()
        except Exception as e:
            out = e
        try:
            self.signals.result.emit(self.key, out)
        except RuntimeError:                                # receiver already gone
            pass


class KeepAwake:
    """Keeps the computer from sleeping while a job runs."""

    def __init__(self):
        self.proc = None

    def on(self):
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        elif sys.platform == "darwin":
            self.proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        elif shutil.which("systemd-inhibit"):
            self.proc = subprocess.Popen(["systemd-inhibit", "--what=idle:sleep", "--who=rawarch", "--why=Archiving photos",
                                          "--mode=block", "sleep", "infinity"])

    def off(self):
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        if self.proc:
            self.proc.terminate()
            self.proc = None


# ---------------------------------------------------------------------- job
class Job(QObject):
    """One rawarch.py run in a child process."""
    event = Signal(dict)
    log = Signal(str)
    finished = Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.p = QProcess(self)
        self.buf = b""
        self.p.readyReadStandardOutput.connect(self._stdout)
        self.p.readyReadStandardError.connect(self._stderr)
        self.p.finished.connect(lambda code, status: self.finished.emit(
            code if status == QProcess.ExitStatus.NormalExit else -1))
        self.p.errorOccurred.connect(self._error)
        self.killer = QTimer(self, singleShot=True, interval=30000, timeout=self.kill)

    def start(self, args):
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUNBUFFERED", "1"); env.insert("PYTHONIOENCODING", "utf-8")
        self.p.setProcessEnvironment(env)
        self.log.emit("$ rawarch " + " ".join(args))
        self.p.start(*child_command(args + ["--progress", "json"]))

    def _stdout(self):
        self.buf += bytes(self.p.readAllStandardOutput())
        *lines, self.buf = self.buf.split(b"\n")
        for raw in lines:
            s = raw.decode("utf-8", "replace").strip()
            if not s:
                continue
            try:
                e = json.loads(s) if s.startswith("{") else None
            except ValueError:
                e = None
            if isinstance(e, dict):
                self.event.emit(e)
            else:
                self.log.emit(s)

    def _stderr(self):
        for s in bytes(self.p.readAllStandardError()).decode("utf-8", "replace").splitlines():
            if s.strip():
                self.log.emit(s)

    def _error(self, err):
        if err == QProcess.ProcessError.FailedToStart:
            self.log.emit(f"Could not start {child_command([])[0]}")
            self.finished.emit(-1)

    def running(self):
        return self.p.state() != QProcess.ProcessState.NotRunning

    def stop(self):
        self.p.write(b"stop\n")

    def cancel(self):
        self.p.write(b"cancel\n")
        self.killer.start()                                 # last resort if the child does not react

    def kill(self):
        if self.running():
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.p.processId())], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                self.p.kill()


# --------------------------------------------------------------------- grid
class Grid(QListWidget):
    """Thumbnail grid. Previews load in background threads, only for the rows on screen, with an LRU cache."""
    opened = Signal(int)

    def __init__(self):
        super().__init__()
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setIconSize(ICON)
        self.setGridSize(QSize(ICON.width() + 20, ICON.height() + 42))
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setWordWrap(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.entries, self.cache, self.pending, self.generation = [], OrderedDict(), set(), 0
        self.pool = QThreadPool(self); self.pool.setMaxThreadCount(3)
        self.sig = Signals(self); self.sig.result.connect(self._loaded)
        self.timer = QTimer(self, singleShot=True, interval=100, timeout=self._request_visible)
        self.verticalScrollBar().valueChanged.connect(self.timer.start)
        self.itemActivated.connect(lambda it: self.opened.emit(self.row(it)))
        self.loading = self._placeholder("…")
        self.nopreview = self._placeholder("no preview")

    def _placeholder(self, text):
        pix = QPixmap(ICON); pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(self.palette().color(QPalette.ColorRole.AlternateBase)); p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRect(0, 0, ICON.width(), ICON.height()), 8, 8)
        p.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, text)
        p.end()
        return pix

    def badged(self, pix, e):
        canvas = QPixmap(ICON); canvas.fill(Qt.GlobalColor.transparent)
        p = QPainter(canvas); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = pix.scaled(ICON, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        p.drawPixmap((ICON.width() - s.width()) // 2, (ICON.height() - s.height()) // 2, s)
        text, color = (("archive", "#2563eb") if e["kind"] == "rawa" else ("✓ archived", "#16a34a") if e.get("archived")
                       else ("TIFF" if e.get("tiff") else "RAW", "#52525b"))
        f = QFont(self.font()); f.setPointSizeF(7.5); f.setBold(True); p.setFont(f)
        r = p.fontMetrics().boundingRect(text).adjusted(-6, -3, 6, 3)
        r.moveBottomLeft(QPoint(6, ICON.height() - 6))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(color)); p.drawRoundedRect(r, 4, 4)
        p.setPen(QColor("white")); p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        p.end()
        return QIcon(canvas)

    def set_entries(self, entries):
        self.pool.clear()
        self.generation += 1
        self.pending.clear()
        self.clear()
        self.entries = entries
        for e in entries:
            it = QListWidgetItem(self.badged(self.cache.get(e["path"], self.loading), e), os.path.basename(e["path"]))
            it.setToolTip(f"{e['path']}\n{human_bytes(e['size'])}")
            self.addItem(it)
        self.timer.start()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.timer.start()

    def _request_visible(self):
        area = self.viewport().rect().adjusted(0, -300, 0, 300)
        for row, e in enumerate(self.entries):
            p = e["path"]
            if p in self.cache or p in self.pending or not self.visualItemRect(self.item(row)).intersects(area):
                continue
            self.pending.add(p)
            self.pool.start(Task(lambda p=p: self._thumb(p), (self.generation, row, p), self.sig))

    @staticmethod
    def _thumb(path):
        img = load_preview(path, 512)
        return img and img.scaled(ICON * 2, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

    def _loaded(self, key, img):
        gen, row, path = key
        self.pending.discard(path)
        pix = QPixmap.fromImage(img) if isinstance(img, QImage) else self.nopreview
        self.cache[path] = pix
        while len(self.cache) > 600:
            self.cache.popitem(last=False)
        if gen == self.generation and row < self.count():
            self.item(row).setIcon(self.badged(pix, self.entries[row]))


# ------------------------------------------------------------------- viewer
class ImageView(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene().addItem(self.item)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setBackgroundBrush(QColor(28, 28, 30))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.fitted = True

    def set_pixmap(self, pix):
        self.item.setPixmap(pix)
        self.scene().setSceneRect(self.item.boundingRect())
        self.fit()

    def fit(self):
        self.fitInView(self.item, Qt.AspectRatioMode.KeepAspectRatio)
        self.fitted = True

    def actual_size(self):
        self.resetTransform()
        self.fitted = False

    def wheelEvent(self, ev):
        f = 1.25 if ev.angleDelta().y() > 0 else 0.8
        self.scale(f, f)
        self.fitted = False

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.fitted:
            self.fit()


class Viewer(QDialog):
    """Full-size preview with metadata. ←/→ previous/next, F fit, 1 actual size, Esc close."""

    def __init__(self, main, entries, index):
        super().__init__(main)
        self.main, self.entries, self.index, self.generation = main, entries, index, 0
        self.setWindowTitle("rawarch viewer")
        self.resize(1280, 820)
        self.view = ImageView()
        side = QWidget(); side.setFixedWidth(320)
        S = QVBoxLayout(side)
        self.title = QLabel(objectName="title"); self.title.setWordWrap(True)
        self.form = QFormLayout()
        self.note = muted(QLabel())
        self.restore_btn = QPushButton("Restore…", clicked=self.restore)
        self.verify_btn = QPushButton("Verify archive", clicked=self.verify)
        reveal_btn = QPushButton("Show in folder", clicked=lambda: reveal(self.entries[self.index]["path"]))
        nav = QHBoxLayout()
        nav.addWidget(QPushButton("◀  Previous", clicked=lambda: self.go(-1)))
        nav.addWidget(QPushButton("Next  ▶", clicked=lambda: self.go(1)))
        S.addWidget(self.title); S.addLayout(self.form); S.addWidget(self.note); S.addStretch()
        for w in (self.restore_btn, self.verify_btn, reveal_btn):
            S.addWidget(w)
        S.addLayout(nav)
        L = QHBoxLayout(self); L.setContentsMargins(0, 0, 0, 0)
        L.addWidget(self.view, 1); L.addWidget(side)
        for key, fn in ((Qt.Key.Key_Left, lambda: self.go(-1)), (Qt.Key.Key_Right, lambda: self.go(1)),
                        (Qt.Key.Key_F, self.view.fit), (Qt.Key.Key_1, self.view.actual_size)):
            QShortcut(QKeySequence(key), self, fn)
        self.sig = Signals(self); self.sig.result.connect(self._loaded)
        self.load()

    def go(self, step):
        self.index = (self.index + step) % len(self.entries)
        self.load()

    def load(self):
        self.generation += 1
        e = self.entries[self.index]
        self.title.setText(os.path.basename(e["path"]))
        while self.form.rowCount():
            self.form.removeRow(0)
        self.form.addRow(muted(QLabel("Loading…")))
        rawa = e["kind"] == "rawa"
        self.restore_btn.setVisible(rawa); self.verify_btn.setVisible(rawa)
        self.note.setText("Archive preview is the 1024 px thumbnail: restore it for full resolution." if rawa
                          else "Pixels of the TIFF (dark linear data stretched automatically)." if e.get("tiff")
                          else "Preview embedded in the RAW file by the camera.")
        self.view.set_pixmap(QPixmap())
        pool = QThreadPool.globalInstance()
        pool.start(Task(lambda p=e["path"]: load_preview(p, None), ("img", self.generation), self.sig))
        pool.start(Task(lambda p=e["path"]: file_info(p), ("info", self.generation), self.sig))

    def _loaded(self, key, out):
        kind, gen = key
        if gen != self.generation:
            return
        if kind == "img":
            if isinstance(out, QImage):
                self.view.set_pixmap(QPixmap.fromImage(out))
            else:
                self.note.setText("No preview available." + (f" ({out})" if isinstance(out, Exception) else ""))
        else:
            while self.form.rowCount():
                self.form.removeRow(0)
            rows = [("Error", str(out))] if isinstance(out, Exception) else out
            for k, v in rows:
                lab = QLabel(v if len(v) < 40 or " " in v else v[:16] + "…" + v[-8:])  # long hashes: shortened
                lab.setWordWrap(True); lab.setToolTip(v)
                lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self.form.addRow(muted(QLabel(k)), lab)

    def restore(self):
        path = self.entries[self.index]["path"]
        d = QFileDialog.getExistingDirectory(self, "Restore into", self.main.out.text() or os.path.dirname(path))
        if d:
            self.main.run(["restore", path, "-o", d], "restore")

    def verify(self):
        self.main.run(["verify", self.entries[self.index]["path"]], "verify")


# --------------------------------------------------------------- main window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"rawarch {rawarch.__version__}")
        self.settings = QSettings(QSettings.defaultFormat(), QSettings.Scope.UserScope, ORG, APP)
        self.job, self.state, self.files, self.suggested, self.scan_gen = None, None, [], "", 0
        self._out_normal = ""
        self.awake = KeepAwake()
        self.tray = None
        self.pool = QThreadPool(self)
        self.sig = Signals(self); self.sig.result.connect(self._scanned)
        self.tools = {}
        for codec in rawarch.CODECS:
            try:
                self.tools[codec] = rawarch.codec_info(codec)
            except rawarch.ToolError as e:
                self.tools[codec] = str(e)
        self._build()
        self._restore_settings()
        self.setAcceptDrops(True)
        self.rescan()

    # ---------------------------------------------------------------- layout
    def _section(self, layout, text):
        layout.addWidget(QLabel(text, objectName="section"))

    def _segmented(self, layout, options, on_change):
        group = QButtonGroup(self)
        row = QHBoxLayout(); row.setSpacing(0)
        for n, (key, (label, _)) in enumerate(options.items()):
            b = QPushButton(label, checkable=True)
            b.setProperty("segment", True)
            b.setProperty("pos", "first" if n == 0 else "last" if n == len(options) - 1 else "mid")
            b.setProperty("key", key)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            group.addButton(b); row.addWidget(b)
        group.buttonToggled.connect(lambda b, on: on and on_change())
        layout.addLayout(row)
        return group

    def _folder_row(self, layout, edit, title):
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        btn = QPushButton("Browse…")
        btn.clicked.connect(lambda: self._browse(edit, title))
        row.addWidget(btn)
        layout.addLayout(row)
        return btn

    def _build(self):
        left = QWidget()
        L = QVBoxLayout(left); L.setContentsMargins(16, 8, 16, 16)
        missing = [f"{c}: {v}" for c, v in self.tools.items() if isinstance(v, str)]
        if missing:
            banner = QLabel("Some codecs are unavailable.\n" + "\n".join(missing), objectName="banner")
            banner.setWordWrap(True); L.addWidget(banner)

        self._section(L, "Source folder")
        self.src = QLineEdit(placeholderText="Choose or drop a folder with RAW, TIFF or .rawa files")
        self.src.editingFinished.connect(self.rescan)
        self._folder_row(L, self.src, "Source folder")
        self.scan_label = muted(QLabel())
        L.addWidget(self.scan_label)
        self.subfolders = QCheckBox("Include subfolders")
        self.subfolders.setToolTip("Subfolders are processed too, and the same folder structure is created in the output.")
        self.subfolders.toggled.connect(self.rescan)
        L.addWidget(self.subfolders)

        self._section(L, "Output folder")
        self.out = QLineEdit(placeholderText="Where archives or restored files go")
        self.out.editingFinished.connect(self._mark_archived)
        self.out_browse = self._folder_row(L, self.out, "Output folder")
        L.addWidget(muted(QLabel("Compress writes .rawa archives here, Decompress writes DNG (from RAW) or TIFF files.")))
        self.in_place = QCheckBox("Compress in place (output = source folder)")
        self.in_place.setToolTip("Lock the output folder to the source folder: archives go next to the originals "
                                 "(and restore goes next to the archives). Non-RAW/TIFF files are skipped.")
        self.in_place.toggled.connect(self._in_place_toggled)
        L.addWidget(self.in_place)

        self._section(L, "Compression")
        self.codec = self._segmented(L, CODECS, self._options_changed)
        for b in self.codec.buttons():
            info = self.tools[b.property("key")]
            b.setEnabled(not isinstance(info, str))
            b.setToolTip(info if isinstance(info, str) else f"{b.text()} {info['version']}  ({info['path']})")
        self.codec_desc = muted(QLabel())
        L.addWidget(self.codec_desc)
        self.mode = self._segmented(L, MODES, self._options_changed)
        mrow = QHBoxLayout()
        self.lossy_tag = QLabel("LOSSY", objectName="lossy")
        self.mode_desc = muted(QLabel())
        mrow.addWidget(self.lossy_tag, 0, Qt.AlignmentFlag.AlignTop); mrow.addWidget(self.mode_desc, 1)
        L.addLayout(mrow)
        self.estimate = QLabel(); self.estimate.setWordWrap(True)
        L.addWidget(self.estimate)

        self._section(L, "Options")
        self.thumbs = QCheckBox("Generate thumbnails")
        L.addWidget(self.thumbs)
        L.addWidget(muted(QLabel("NAME.rawa.jpg, 1024 px, with capture date and archive reference: browse the "
                                 "archive in any photo app without restoring.")))
        self.delete = QCheckBox("Delete originals after compressing", objectName="danger")
        self.delete.setStyleSheet("QCheckBox#danger { color: #dc2626; font-weight: 600; }")
        self.delete.toggled.connect(self._update)
        L.addWidget(self.delete)
        L.addWidget(muted(QLabel("Each RAW is permanently deleted only after its archive has been verified "
                                 "(not moved to a Trash bin).")))

        self.adv_btn = QToolButton(text="Advanced", checkable=True)
        self.adv_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.adv_btn.setArrowType(Qt.ArrowType.RightArrow)
        self.adv_btn.setStyleSheet("QToolButton { border: none; font-weight: 600; margin-top: 10px; }")
        L.addWidget(self.adv_btn)
        self.adv = QWidget(); A = QVBoxLayout(self.adv); A.setContentsMargins(12, 0, 0, 0)
        jrow = QHBoxLayout()
        jrow.addWidget(QLabel("Parallel jobs"))
        self.jobs = QSpinBox(minimum=1, maximum=os.cpu_count() or 1)
        self.jobs.setToolTip("OpenZL: files compressed at the same time (one core each).\n"
                             "licmt: threads used inside each file.")
        self.jobs.valueChanged.connect(self._options_changed)
        jrow.addWidget(self.jobs); jrow.addStretch()
        A.addLayout(jrow)
        self.ram = muted(QLabel()); A.addWidget(self.ram)
        self.skip = QCheckBox("Skip files already done")
        self.skip.setToolTip("Resume an interrupted run: files whose archive (or DNG) already exists are skipped.")
        A.addWidget(self.skip)
        for c, info in self.tools.items():
            lab = muted(QLabel(f"{c} {info['version']}" if not isinstance(info, str) else f"{c}: not found"))
            lab.setToolTip(info["path"] if not isinstance(info, str) else info)
            A.addWidget(lab)
        self.verify_btn = QPushButton("Verify archives in the source folder")
        self.verify_btn.clicked.connect(lambda: self.run(
            ["verify", self.src.text().strip()] + ([] if self.subfolders.isChecked() else ["--no-recursive"]), "verify"))
        A.addWidget(self.verify_btn)
        self.adv.setVisible(False)
        self.adv_btn.toggled.connect(lambda on: (self.adv.setVisible(on), self.adv_btn.setArrowType(
            Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)))
        L.addWidget(self.adv)
        L.addStretch()

        scroll = QScrollArea(); scroll.setWidget(left); scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        panel = QWidget(); panel.setMinimumWidth(400)       # the buttons stay visible when the options scroll
        V = QVBoxLayout(panel); V.setContentsMargins(0, 0, 0, 0); V.setSpacing(0)
        V.addWidget(scroll, 1)
        brow = QHBoxLayout(); brow.setContentsMargins(16, 8, 16, 12)
        self.compress_btn = QPushButton("Compress!", objectName="primary", clicked=self.compress)
        self.decompress_btn = QPushButton("Decompress!", objectName="secondary", clicked=self.decompress)
        brow.addWidget(self.compress_btn, 1); brow.addWidget(self.decompress_btn, 1)
        V.addLayout(brow)

        right = QWidget(); R = QVBoxLayout(right); R.setContentsMargins(8, 8, 8, 0)
        self.grid_label = muted(QLabel())
        R.addWidget(self.grid_label)
        self.grid = Grid()
        self.grid.opened.connect(self.open_viewer)
        R.addWidget(self.grid, 1)

        split = QSplitter(); split.addWidget(panel); split.addWidget(right)
        split.setStretchFactor(1, 1); split.setSizes([420, 900])

        prog = QFrame(objectName="progress"); P = QVBoxLayout(prog); P.setContentsMargins(16, 8, 16, 8)
        prow = QHBoxLayout()
        self.status = QLabel("Ready."); self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.stop_btn = QPushButton("Stop after this file", clicked=self.stop)
        self.cancel_btn = QPushButton("Cancel now", clicked=self.cancel)
        self.log_btn = QToolButton(text="Log", checkable=True)
        prow.addWidget(self.status, 1); prow.addWidget(self.stop_btn); prow.addWidget(self.cancel_btn); prow.addWidget(self.log_btn)
        P.addLayout(prow)
        self.bar = QProgressBar(maximum=1000, textVisible=False); self.bar.setFixedHeight(8)
        P.addWidget(self.bar)
        self.log = QPlainTextEdit(readOnly=True); self.log.setMaximumBlockCount(5000)
        self.log.setFont(QFont("Consolas" if os.name == "nt" else "Menlo" if sys.platform == "darwin" else "Monospace", 9))
        self.log.setVisible(False); self.log.setMinimumHeight(160)
        self.log_btn.toggled.connect(self.log.setVisible)
        P.addWidget(self.log)

        central = QWidget(); C = QVBoxLayout(central); C.setContentsMargins(0, 0, 0, 0); C.setSpacing(0)
        C.addWidget(split, 1); C.addWidget(prog)
        self.setCentralWidget(central)
        self.resize(1360, 860)

    # -------------------------------------------------------------- settings
    def _restore_settings(self):
        s = self.settings
        self.src.setText(s.value("source", "")); self.out.setText(s.value("output", ""))
        self._out_normal = self.out.text()
        self.suggested = s.value("suggested", "")
        self.subfolders.setChecked(s.value("subfolders", True, bool))
        self.thumbs.setChecked(s.value("thumbs", True, bool))
        self.skip.setChecked(s.value("skip_existing", True, bool))
        self.jobs.setValue(int(s.value("jobs", os.cpu_count() or 1)))
        available = [c for c in rawarch.CODECS if not isinstance(self.tools[c], str)]
        codec = s.value("codec", "openzl")
        codec = codec if codec in available else (available[0] if available else "openzl")
        for b in self.codec.buttons():
            b.setChecked(b.property("key") == codec)
        mode = s.value("mode", "lossless")
        for b in self.mode.buttons():
            b.setChecked(b.property("key") == mode)
        if s.value("geometry"):
            self.restoreGeometry(s.value("geometry"))
        self.in_place.setChecked(s.value("in_place", False, bool))
        self._options_changed()                             # "delete originals" is never remembered

    def _save_settings(self):
        s = self.settings
        out = self._out_normal if self.in_place.isChecked() else self.out.text()
        for k, v in (("source", self.src.text()), ("output", out), ("suggested", self.suggested),
                     ("in_place", self.in_place.isChecked()),
                     ("subfolders", self.subfolders.isChecked()), ("thumbs", self.thumbs.isChecked()),
                     ("skip_existing", self.skip.isChecked()), ("jobs", self.jobs.value()),
                     ("codec", self.codec_key()), ("mode", self.mode_key()), ("geometry", self.saveGeometry())):
            s.setValue(k, v)

    def codec_key(self):
        b = self.codec.checkedButton()
        return b.property("key") if b else None

    def mode_key(self):
        b = self.mode.checkedButton()
        return b.property("key") if b else "lossless"

    # ------------------------------------------------------------ source scan
    def _output_path(self):
        if self.in_place.isChecked():
            src = self.src.text().strip()
            return os.path.normpath(src) if src else ""
        return self.out.text().strip()

    def _sync_in_place(self):
        if self.in_place.isChecked():
            self.out.setText(self._output_path())
            self._mark_archived()

    def _in_place_toggled(self, on):
        if on:
            self._out_normal = self.out.text()
            self._sync_in_place()
        else:
            self.out.setText(self._out_normal)
            self._mark_archived()
        self._update()

    def _browse(self, edit, title):
        if edit is self.out and self.in_place.isChecked():
            return
        d = QFileDialog.getExistingDirectory(self, title, edit.text() or os.path.expanduser("~"))
        if d:
            edit.setText(os.path.normpath(d))
            self.rescan() if edit is self.src else self._mark_archived()

    def set_source(self, path):
        self.src.setText(os.path.normpath(path))
        self.rescan()

    def dragEnterEvent(self, ev):
        urls = ev.mimeData().urls()
        if urls and os.path.isdir(urls[0].toLocalFile()):
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        self.set_source(ev.mimeData().urls()[0].toLocalFile())

    def rescan(self):
        self.scan_gen += 1
        self._sync_in_place()
        src = self.src.text().strip()
        if not src or not os.path.isdir(src):
            self.files = []
            self.scan_label.setText("Folder not found." if src else "")
            self._show_files()
            return
        self.scan_label.setText("Scanning…")
        self.pool.start(Task(lambda: scan(src, self.subfolders.isChecked()), self.scan_gen, self.sig))

    def _scanned(self, gen, files):
        if gen != self.scan_gen:
            return
        self.files = [] if isinstance(files, Exception) else files
        raws = [f for f in self.files if f["kind"] == "raw"]
        rawas = [f for f in self.files if f["kind"] == "rawa"]
        self.scan_label.setText(f"{len(raws)} RAW/TIFF · {human_bytes(sum(f['size'] for f in raws))}    "
                                f"{len(rawas)} archives · {human_bytes(sum(f['size'] for f in rawas))}"
                                if not isinstance(files, Exception) else f"Cannot read the folder: {files}")
        src = os.path.normpath(self.src.text().strip())
        sugg = src + "-rawa" if raws else src + "-dng" if rawas else ""
        if not self.in_place.isChecked() and sugg and (
                not self.out.text().strip() or self.out.text().strip() == self.suggested):
            self.out.setText(sugg)
        self.suggested = sugg or self.suggested
        self._show_files()

    def _mark_archived(self):
        """Marks the RAW files whose archive already exists in the output folder, and refreshes the grid."""
        out, src, tree = self._output_path(), self.src.text().strip(), self.subfolders.isChecked()
        for f in self.files:
            if f["kind"] == "raw":
                od = rawarch.out_dir_for(f["path"], [src], out, tree) if out else ""
                f["archived"] = bool(out) and os.path.exists(
                    os.path.join(od, os.path.splitext(os.path.basename(f["path"]))[0] + ".rawa"))
        n, done = len(self.files), sum(1 for f in self.files if f.get("archived"))
        self.grid_label.setText((f"{n} file{'s' * (n != 1)}" if n else "No RAW or TIFF files or archives here yet.")
                                + (f" · {done} already archived in the output folder" if done else ""))
        self.grid.set_entries(self.files)
        self._update()

    _show_files = _mark_archived

    # ----------------------------------------------------------- option state
    def _options_changed(self):
        codec, mode = self.codec_key(), self.mode_key()
        if codec:
            self.codec_desc.setText(CODECS[codec][1])
        self.mode_desc.setText(MODES[mode][1])
        self.lossy_tag.setVisible(mode != "lossless")
        jobs = self.jobs.value()
        self.ram.setText(f"Peak RAM ≈ {1.5 + 0.135 * jobs:.1f} GB with licmt, ≈ {0.3 * jobs:.1f} GB with OpenZL on "
                         f"12 MP files (more on larger sensors). Lower jobs if memory runs out.")
        self._update()

    def _update(self):
        raws = [f for f in self.files if f["kind"] == "raw"]
        rawas = [f for f in self.files if f["kind"] == "rawa"]
        running = self.job is not None
        codec, mode = self.codec_key(), self.mode_key()
        if raws and codec:
            total = sum(f["size"] for f in raws)
            secs = est_seconds(codec, mode, len(raws), self.jobs.value(), total)
            ratio = RATIO[codec, mode]
            pct = round((1 - ratio) * 100)
            self.estimate.setText(f"{len(raws)} photo{'s' * (len(raws) != 1)}: ≈ {human_bytes(total * ratio)} of archives "
                                  f"(from {human_bytes(total)}, -{pct}%), ≈ {human_time(secs)}.")
            conc = max(1, round(min(self.jobs.value(), len(raws), (os.cpu_count() or 1) * 0.8)))
            self.estimate.setToolTip(f"Estimated reduction: about {pct}% smaller (archive ≈ {100 * ratio:.0f}% "
                                     "of the originals). Actual sizes vary with camera, ISO and content; a mode "
                                     "that falls back to a less lossy one gives larger archives."
                                     + (f"\nTime estimate scales with total file size and {conc} OpenZL file"
                                        f"{'s' if conc != 1 else ''} in parallel (CPU-bound)."
                                        if codec == "openzl" else ""))
        else:
            self.estimate.setText("")
            self.estimate.setToolTip("")
        out = bool(self._output_path())
        why_c = ("A job is running." if running else "No RAW or TIFF files in the source folder." if not raws else
                 "Choose an output folder." if not out else "No codec available." if not codec else "")
        why_d = ("A job is running." if running else "No .rawa archives in the source folder." if not rawas else
                 "Choose an output folder." if not out else "")
        self.compress_btn.setEnabled(not why_c); self.compress_btn.setToolTip(why_c)
        self.decompress_btn.setEnabled(not why_d); self.decompress_btn.setToolTip(why_d)
        self.verify_btn.setEnabled(not running and bool(rawas))
        for w in (self.src, self.in_place, self.subfolders, self.thumbs, self.delete, self.jobs, self.skip,
                  *self.codec.buttons(), *self.mode.buttons()):
            if w in self.codec.buttons():
                w.setEnabled(not running and not isinstance(self.tools[w.property("key")], str))
            else:
                w.setEnabled(not running)
        locked = self.in_place.isChecked()
        self.out.setEnabled(not running and not locked)
        self.out_browse.setEnabled(not running and not locked)
        self.out.setToolTip("Locked to the source folder: Compress in place is on." if locked else "")
        self.stop_btn.setVisible(running); self.cancel_btn.setVisible(running)

    # ------------------------------------------------------------------- jobs
    def _tree_args(self):
        return ["--keep-tree"] if self.subfolders.isChecked() else ["--no-recursive"]

    def confirm_delete(self, raws):
        total = sum(f["size"] for f in raws)
        text = (f"After each archive is created and verified, its original RAW file will be permanently deleted.\n\n"
                f"{len(raws)} files, {human_bytes(total)}.")
        if self.mode_key() != "lossless":
            text += (f"\n\nMode {self.mode_key()} is LOSSY: the discarded detail cannot be recovered "
                     f"and the original is deleted permanently.")
        box = QMessageBox(QMessageBox.Icon.Warning, "Delete originals?", text, parent=self)
        ok = box.addButton("Archive and permanently delete originals", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return box.clickedButton() is ok

    def compress(self):
        raws = [f for f in self.files if f["kind"] == "raw"]
        if self.delete.isChecked() and not self.confirm_delete(raws):
            return
        args = ["archive", self.src.text().strip(), "-o", self._output_path(), "--codec", self.codec_key(),
                "--mode", self.mode_key(), "-j", str(self.jobs.value())] + self._tree_args()
        args += ["--thumbs"] * self.thumbs.isChecked() + ["--skip-existing"] * self.skip.isChecked()
        args += ["--delete-originals"] * self.delete.isChecked()
        self.run(args, "archive")

    def decompress(self):
        args = ["restore", self.src.text().strip(), "-o", self._output_path(), "-j", str(self.jobs.value())]
        args += self._tree_args() + ["--skip-existing"] * self.skip.isChecked()
        self.run(args, "restore")

    def run(self, args, kind):
        if self.job is not None:
            QMessageBox.information(self, "rawarch", "A job is already running.")
            return
        self._save_settings()
        self.state = {"kind": kind, "args": args, "total": 0, "bytes": 0, "done_bytes": 0, "work_bytes": 0,
                      "in": 0, "out": 0, "ok": 0, "skipped": 0, "failed": [], "i": 0, "cur": "", "cur_bytes": 0,
                      "stage": "", "frac": 0.0, "active": {}, "start": time.time(), "end": None, "fatal": None}
        self.job = Job(self)
        self.job.event.connect(self._event)
        self.job.log.connect(self.log.appendPlainText)
        self.job.finished.connect(self._finished)
        self.bar.setValue(0)
        self.awake.on()
        self._update()
        self.job.start(args)
        self._status()

    def stop(self):
        if self.job:
            self.job.stop()
            self.stop_btn.setEnabled(False)
            self.state["end"] = "stopping"
            self._status()

    def cancel(self):
        if self.job:
            self.job.cancel()
            self.cancel_btn.setEnabled(False); self.stop_btn.setEnabled(False)
            self.state["end"] = "cancelling"
            self._status()

    def _event(self, e):
        s, ev = self.state, e.get("event")
        if ev == "start":
            s["total"], s["bytes"] = e["total"], max(e["bytes"], 1)
            s["active"].clear()
        elif ev == "file":
            s["i"] = max(s["i"], e["i"])
            s["cur"], s["cur_bytes"], s["stage"], s["frac"] = os.path.basename(e["path"]), e["bytes"], "", 0.0
            s["active"][e["i"]] = {"path": os.path.basename(e["path"]), "bytes": e["bytes"], "stage": "", "frac": 0.0}
        elif ev == "stage":
            st, fr = STAGES.get(e["stage"], e["stage"]), STAGE_DONE[s["kind"]].get(e["stage"], 0.0)
            s["stage"], s["frac"] = st, max(s["frac"], fr)
            ent = s["active"].get(e.get("i"))
            if ent is not None:
                ent["stage"] = st
                ent["frac"] = max(ent["frac"], fr)
        elif ev == "done":
            ent = s["active"].pop(e.get("i"), None)
            size = ent["bytes"] if ent is not None else e.get("in_bytes", 0)
            s["ok"] += 1; s["done_bytes"] += size; s["work_bytes"] += size
            if "in_bytes" in e and s["kind"] == "archive":
                s["in"] += e["in_bytes"]; s["out"] += e["out_bytes"]
            fb = e.get("fallback")
            self.log.appendPlainText(f"OK  {e['path']}" + (f" -> {e['out']}" if "out" in e else "")
                                     + (f"  ({e.get('mode', '')} instead of {fb['requested_mode']})" if fb else ""))
        elif ev == "skip":
            s["skipped"] += 1; s["done_bytes"] += e["bytes"]
        elif ev == "error":
            ent = s["active"].pop(e.get("i"), None)
            if ent is not None:
                s["done_bytes"] += ent["bytes"]
            s["failed"].append((e.get("path", ""), e["message"]))
            self.log.appendPlainText(f"ERROR  {e.get('path', '')}: {e['message']}")
        elif ev == "warning":
            self.log.appendPlainText(f"WARNING  {e['message']}")
        elif ev == "fatal":
            s["fatal"] = e["message"]
            self.log.appendPlainText(f"ERROR  {e['message']}")
        elif ev in ("stopped", "cancelled"):
            s["end"] = ev
        partial = sum(ent["bytes"] * ent["frac"] for ent in s["active"].values())
        self.bar.setValue(int(1000 * min(s["done_bytes"] + partial, s["bytes"]) / s["bytes"]) if s["bytes"] else 0)
        self._status()

    def _status(self):
        s = self.state
        verb = {"archive": "Compressing", "restore": "Decompressing", "verify": "Verifying"}[s["kind"]]
        done_n = s["ok"] + len(s["failed"]) + s["skipped"]
        active = s["active"]
        parts = [f"{verb} {min(done_n, s['total'])}/{s['total']}" if s["total"] else f"{verb}…"]
        if len(active) == 1:
            ent = next(iter(active.values()))
            parts.append(ent["path"] + (f" · {ent['stage']}" if ent["stage"] else ""))
        elif active:
            parts.append(f"{len(active)} files in parallel")
        if s["in"]:
            parts.append(f"{100 * s['out'] / s['in'] - 100:+.0f} % so far")
        elapsed = time.time() - s["start"]
        if s["work_bytes"] and s["bytes"] > s["done_bytes"]:
            parts.append(f"about {human_time(elapsed / s['work_bytes'] * (s['bytes'] - s['done_bytes']))} left")
        if s["end"] in ("stopping", "cancelling"):
            parts.append("stopping after this file…" if s["end"] == "stopping" else "cancelling…")
        self.status.setText("   ·   ".join(parts))

    def _finished(self, code):
        s, self.job = self.state, None
        self.awake.off()
        self.stop_btn.setEnabled(True); self.cancel_btn.setEnabled(True)
        elapsed = human_time(time.time() - s["start"])
        what = {"archive": "Compression", "restore": "Decompression", "verify": "Verification"}[s["kind"]]
        if s["fatal"]:
            title, text = f"{what} not started", s["fatal"]
        elif s["end"] == "cancelled" or code == 3:
            title, text = f"{what} cancelled", "The file in progress was discarded; finished files are kept."
        else:
            title = f"{what} stopped" if s["end"] == "stopped" else f"{what} finished"
            text = f"{s['ok']} done, {len(s['failed'])} failed, {s['skipped']} skipped, in {elapsed}."
            if s["in"]:
                text += f"\n{human_bytes(s['in'])} → {human_bytes(s['out'])} ({100 * s['out'] / s['in'] - 100:+.1f} %)."
            if code not in (0, 1) and not s["failed"]:
                text += f"\nThe job ended unexpectedly (exit code {code}): see the log."
        self.status.setText(title + ". " + text.splitlines()[0])
        self.bar.setValue(1000 if not s["failed"] and code == 0 else self.bar.value())
        self._notify(title, text)
        box = QMessageBox(QMessageBox.Icon.Warning if s["failed"] or s["fatal"] or code not in (0,) else
                          QMessageBox.Icon.Information, title, text, parent=self)
        if s["failed"]:
            box.setDetailedText("\n".join(f"{p}: {m}" for p, m in s["failed"]))
            if s["kind"] in ("archive", "restore"):
                retry = box.addButton("Retry failed", QMessageBox.ButtonRole.ActionRole)
                retry.clicked.connect(lambda: self.run(s["args"] + ["--skip-existing"] * ("--skip-existing" not in s["args"]),
                                                       s["kind"]))
        if s["kind"] in ("archive", "restore") and "-o" in s["args"]:
            out = s["args"][s["args"].index("-o") + 1]
            if os.path.isdir(out):
                box.addButton("Open output folder", QMessageBox.ButtonRole.HelpRole).clicked.connect(
                    lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(out)))
        box.addButton(QMessageBox.StandardButton.Ok)
        box.open()                                          # not modal-blocking: the window stays usable
        self.summary = box
        self.rescan()
        self._update()

    def _notify(self, title, text):
        QApplication.alert(self)
        if self.isActiveWindow() or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self.tray is None:
            self.tray = QSystemTrayIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DriveHDIcon), self)
            self.tray.show()
        self.tray.showMessage(title, text.splitlines()[0])

    # ----------------------------------------------------------------- viewer
    def open_viewer(self, row):
        if 0 <= row < len(self.files):
            Viewer(self, self.files, row).show()

    def closeEvent(self, ev):
        if self.job is not None:
            r = QMessageBox.question(self, "Quit rawarch?", "A job is running. Cancel it and quit?\n"
                                     "Files already finished are kept.")
            if r != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
            self.job.cancel()
            if not self.job.p.waitForFinished(30000):
                self.job.kill()
            self.awake.off()
        self._save_settings()
        ev.accept()


def setup_app(app):
    app.setOrganizationName(ORG); app.setApplicationName(APP)
    app.setStyle("Fusion")                                  # same look on every OS; follows the system light/dark theme
    app.setStyleSheet(QSS)


def main():
    app = QApplication(sys.argv)
    setup_app(app)
    w = MainWindow()
    w.show()
    if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
        w.set_source(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
