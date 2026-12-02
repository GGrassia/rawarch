"""
GUI tests (pytest + pytest-qt), run without a display:  python -m pytest tests/test_gui.py
They drive the real window and real jobs (child processes) on small synthetic DNGs, so licmt and/or zli are needed
as for test_end_to_end.py. Set RAWARCH_GUI_SHOTS=folder to save screenshots of the window.
"""
import os, sys

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":                                           # the offscreen platform finds no fonts on its own
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

from PySide6.QtCore import QSettings  # noqa: E402

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, ".."))
sys.path.insert(0, here)
import rawarch, rawarch_gui  # noqa: E402
from test_end_to_end import synthetic_dng  # noqa: E402


def codecs():
    out = []
    for c in rawarch.CODECS:
        try:
            rawarch.codec_info(c); out.append(c)
        except rawarch.ToolError:
            pass
    return out


def shot(widget, name):
    d = os.environ.get("RAWARCH_GUI_SHOTS")
    if d:
        from PySide6.QtWidgets import QApplication
        QApplication.processEvents()                              # pending layout requests
        os.makedirs(d, exist_ok=True)
        widget.grab().save(os.path.join(d, name + ".png"))


@pytest.fixture(autouse=True)
def app_settings(qapp, tmp_path):
    rawarch_gui.setup_app(qapp)
    if os.name == "nt":
        from PySide6.QtGui import QFont
        qapp.setFont(QFont("Segoe UI", 9))                            # what the desktop platform would pick
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)          # never touch the real user settings
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))


@pytest.fixture
def win(qtbot):
    w = rawarch_gui.MainWindow()
    qtbot.addWidget(w)
    w.resize(1360, 860)
    w.show()
    yield w
    if w.job is not None:
        w.job.kill()


def pick(group, key):
    for b in group.buttons():
        if b.property("key") == key:
            b.click()


def wait_job(qtbot, win, timeout=180000):
    qtbot.waitUntil(lambda: win.job is None, timeout=timeout)


def test_compress_then_decompress(win, qtbot, tmp_path):
    shoot = tmp_path / "shoot"
    (shoot / "day2").mkdir(parents=True)
    synthetic_dng(str(shoot / "A")); synthetic_dng(str(shoot / "day2" / "B"), seed=8)
    win.subfolders.setChecked(True)
    win.set_source(str(shoot))
    qtbot.waitUntil(lambda: len(win.files) == 2, timeout=10000)
    assert win.out.text() == str(shoot) + "-rawa"                   # suggested output
    assert win.compress_btn.isEnabled() and not win.decompress_btn.isEnabled()
    assert "RAW files" in win.decompress_btn.toolTip() or "archives" in win.decompress_btn.toolTip()
    pick(win.codec, codecs()[-1])
    pick(win.mode, "lossless")
    win.thumbs.setChecked(True)
    qtbot.waitUntil(lambda: len(win.grid.cache) == 2, timeout=20000)  # previews loaded in the background
    shot(win, "1-source")

    win.compress_btn.click()
    assert win.job is not None and not win.compress_btn.isEnabled()
    wait_job(qtbot, win)
    arc = tmp_path / "shoot-rawa"
    assert win.state["ok"] == 2 and not win.state["failed"], win.log.toPlainText()
    assert (arc / "A.rawa").exists() and (arc / "A.rawa.jpg").exists() and (arc / "day2" / "B.rawa").exists()
    assert "finished" in win.summary.windowTitle()
    qtbot.waitUntil(lambda: all(f.get("archived") for f in win.files), timeout=10000)
    shot(win, "2-compressed")
    win.summary.close()

    win.set_source(str(arc))
    qtbot.waitUntil(lambda: len(win.files) == 2 and win.decompress_btn.isEnabled(), timeout=10000)
    assert not win.compress_btn.isEnabled()
    assert win.out.text() == str(arc) + "-dng"                     # suggestion follows the source content
    win.decompress_btn.click()
    wait_job(qtbot, win)
    dng = tmp_path / "shoot-rawa-dng"
    assert win.state["ok"] == 2, win.log.toPlainText()
    assert (dng / "A.dng").exists() and (dng / "day2" / "B.dng").exists()


def test_viewer(win, qtbot, tmp_path):
    src, _ = synthetic_dng(str(tmp_path / "V"))
    out, *_ = rawarch.archive_one(src, str(tmp_path / "arc"), "lossless", 2, True, codecs()[-1], thumb=True)
    entries = [{"path": src, "size": 1, "kind": "raw"}, {"path": out, "size": 1, "kind": "rawa"}]
    v = rawarch_gui.Viewer(win, entries, 1)
    qtbot.addWidget(v)
    v.show()
    qtbot.waitUntil(lambda: not v.view.item.pixmap().isNull() and v.form.rowCount() > 3, timeout=20000)
    labels = [v.form.itemAt(i, v.form.ItemRole.LabelRole).widget().text() for i in range(v.form.rowCount())]
    assert "Codec" in labels and "SHA-256" in labels and v.restore_btn.isVisible()
    shot(v, "3-viewer")
    v.go(-1)                                                          # the RAW: embedded preview + EXIF
    qtbot.waitUntil(lambda: not v.view.item.pixmap().isNull() and v.form.rowCount() > 1, timeout=20000)
    assert not v.restore_btn.isVisible()


@pytest.mark.skipif("openzl" not in codecs(), reason="TIFF sources need zli")
def test_tiff_source(win, qtbot, tmp_path):
    import numpy as np, tifffile
    shoot = tmp_path / "mixed"; shoot.mkdir()
    synthetic_dng(str(shoot / "A"))
    sky = (0.02 + np.random.default_rng(1).normal(0, 0.002, (200, 300))).astype(np.float32)   # dark linear stack
    tifffile.imwrite(str(shoot / "S.tif"), sky)
    win.subfolders.setChecked(False)
    win.set_source(str(shoot))
    qtbot.waitUntil(lambda: len(win.files) == 2 and win.compress_btn.isEnabled(), timeout=10000)
    assert [f["tiff"] for f in sorted(win.files, key=lambda f: f["path"])] == [False, True]
    pick(win.codec, "openzl"); pick(win.mode, "lossless")
    qtbot.waitUntil(lambda: len(win.grid.cache) == 2, timeout=20000)
    win.compress_btn.click()
    wait_job(qtbot, win)
    assert win.state["ok"] == 2 and not win.state["failed"], win.log.toPlainText()
    win.summary.close()
    arc = tmp_path / "mixed-rawa"
    win.set_source(str(arc))
    qtbot.waitUntil(lambda: win.decompress_btn.isEnabled(), timeout=10000)
    win.decompress_btn.click()
    wait_job(qtbot, win)
    res = tmp_path / "mixed-rawa-dng"
    assert (res / "A.dng").exists() and (res / "S.tif").exists(), win.log.toPlainText()
    assert np.array_equal(tifffile.imread(str(res / "S.tif")), sky)
    v = rawarch_gui.Viewer(win, [{"path": str(shoot / "S.tif"), "size": 1, "kind": "raw", "tiff": True}], 0)
    qtbot.addWidget(v); v.show()
    qtbot.waitUntil(lambda: not v.view.item.pixmap().isNull() and v.form.rowCount() >= 1, timeout=20000)
    assert "TIFF" in v.note.text()


@pytest.mark.skipif("licmt" not in codecs(), reason="needs licmt (slow enough to cancel)")
def test_cancel(win, qtbot, tmp_path):
    d = tmp_path / "big"; d.mkdir()
    synthetic_dng(str(d / "BIG"), h=2048, w=3072)
    win.subfolders.setChecked(False)
    win.set_source(str(d))
    qtbot.waitUntil(lambda: win.compress_btn.isEnabled(), timeout=10000)
    pick(win.codec, "licmt")
    win.jobs.setValue(1)
    win.compress_btn.click()
    qtbot.waitUntil(lambda: win.state["stage"] == "compressing", timeout=60000)
    shot(win, "4-running")
    win.cancel_btn.click()
    wait_job(qtbot, win, 60000)
    assert win.state["end"] == "cancelled" and "cancelled" in win.summary.windowTitle()
    assert not any(n.endswith(".partial") for n in os.listdir(tmp_path / "big-rawa"))


def test_delete_needs_confirmation(win, qtbot, tmp_path, monkeypatch):
    synthetic_dng(str(tmp_path / "D"))
    win.subfolders.setChecked(False)
    win.set_source(str(tmp_path))
    qtbot.waitUntil(lambda: win.compress_btn.isEnabled(), timeout=10000)
    win.delete.setChecked(True)
    asked = []
    monkeypatch.setattr(win, "confirm_delete", lambda raws: asked.append(len(raws)) or False)
    win.compress_btn.click()
    assert asked == [1] and win.job is None                           # declined: nothing runs
    assert (tmp_path / "D.dng").exists()


def test_delete_not_remembered(qtbot):
    w = rawarch_gui.MainWindow(); qtbot.addWidget(w)
    w.delete.setChecked(True); pick(w.mode, "q050")
    w.close()
    w2 = rawarch_gui.MainWindow(); qtbot.addWidget(w2)
    assert not w2.delete.isChecked() and w2.mode_key() == "q050"
