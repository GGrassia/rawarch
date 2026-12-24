#!/usr/bin/env python3
"""
Builds rawarch as a single executable file (CLI and GUI together, with licmt and zli inside) for the system it runs
on: Windows, Linux or macOS. PyInstaller does not cross-compile: build each system on that system (Linux also through
Docker, see build-linux-docker.*).

Run it through build-windows.ps1 or build-unix.sh, which prepare a venv with the pinned versions of
requirements-build.txt. Directly:

    python packaging/build.py [--licmt PATH] [--zli PATH] [--no-test]

Steps:
  1. tools: licmt and zli from --licmt/--zli, else ../dist/<system>/ next to the rawarch project; if missing,
     licmt is compiled from ../licmt (Linux/macOS: make) and zli is downloaded (Windows: official OpenZL v0.3.0
     release binary, checked against its SHA-256) or compiled from the v0.3.0 sources (Linux/macOS: git + make);
  2. licmt conformance: licmt's selftest.py and run_vectors.py must pass (archives must decode on every system);
  3. PyInstaller --onefile: dist/rawarch-<version>-<system>-<arch>[.exe] in the rawarch project;
  4. smoke test of the built file: --version; archive, verify and restore of synthetic Bayer and X-Trans DNGs with
     both codecs, lossless (pixels compared) and q025; --progress json (what the GUI uses); a forced fallback to
     lossless; the GUI starts and stays up (Qt "offscreen" platform, nothing shown);
  5. SHA-256 next to the executable.
"""
import argparse, hashlib, json, os, platform, plistlib, shutil, signal, stat, subprocess, sys, tempfile, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)                       # rawarch/
ROOT = os.path.dirname(PROJECT)                       # raw-archive/: licmt/ and dist/ live here
SYSTEM = "windows" if os.name == "nt" else "macos" if sys.platform == "darwin" else "linux"
EXE = ".exe" if os.name == "nt" else ""
OPENZL_TAG = "v0.3.0"
OPENZL_REPO = "https://github.com/facebook/openzl"
ZLI_WINDOWS_URL = f"{OPENZL_REPO}/releases/download/{OPENZL_TAG}/openzl-cli-windows-x64.exe"
ZLI_WINDOWS_SHA256 = "ed535417d2266661244a69d6eed9b7ec7f5800b982d1885db8f02006cb24ebcf"
# PyInstaller work files and compiled tools; the Docker build keeps them inside the container
WORK = os.environ.get("RAWARCH_BUILD_WORK") or os.path.join(PROJECT, "build", f"pyinstaller-{SYSTEM}")
APP_NAME = "Rawarch"
BUNDLE_ID = "com.ggrassia.rawarch"


def log(msg):
    print(f"[build] {msg}", flush=True)


def fail(msg):
    sys.exit(f"[build] ERROR: {msg}")


def run(cmd, **kw):
    log("$ " + " ".join(str(c) for c in cmd))
    return subprocess.run(cmd, check=True, **kw)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def version():
    with open(os.path.join(PROJECT, "VERSION")) as f:
        return f.read().strip()


def arch():
    m = platform.machine().lower()
    return {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(m, m)


# ------------------------------------------------------------------ tools
def find_licmt(given):
    if given:
        return given
    p = os.path.join(ROOT, "dist", SYSTEM, "licmt" + EXE)
    if os.path.isfile(p):
        return p
    src = os.path.join(ROOT, "licmt")
    if not os.path.isdir(src):
        fail(f"licmt not found in {p} and no licmt project in {src}: pass --licmt PATH")
    if os.name == "nt":
        fail(f"licmt.exe not found in {p}: build it with {os.path.join(src, 'build-windows.bat')} (MinGW-w64 gcc) "
             "and pass --licmt PATH, or copy it there")
    build_dir = os.path.join(WORK, "licmt-src")          # compiled in a copy: the licmt project stays untouched
    shutil.rmtree(build_dir, ignore_errors=True)
    shutil.copytree(src, build_dir, ignore=shutil.ignore_patterns(".git", "licmt", "licmt.exe", "__pycache__"))
    run(["make", "-C", build_dir, "licmt"])               # the Makefile carries the mandatory floating-point flags
    return os.path.join(build_dir, "licmt")


def find_zli(given):
    if given:
        return given
    p = os.path.join(ROOT, "dist", SYSTEM, "zli" + EXE)
    if os.path.isfile(p):
        return p
    os.makedirs(WORK, exist_ok=True)
    if os.name == "nt":
        dst = os.path.join(WORK, "zli.exe")
        if not os.path.isfile(dst) or sha256(dst) != ZLI_WINDOWS_SHA256:
            log(f"downloading {ZLI_WINDOWS_URL}")
            urllib.request.urlretrieve(ZLI_WINDOWS_URL, dst + ".part")
            if sha256(dst + ".part") != ZLI_WINDOWS_SHA256:
                fail("downloaded zli.exe has the wrong SHA-256: not using it")
            os.replace(dst + ".part", dst)
        return dst
    src = os.path.join(WORK, f"openzl-{OPENZL_TAG}")
    if not os.path.isdir(src):
        run(["git", "clone", "--depth", "1", "--branch", OPENZL_TAG, OPENZL_REPO, src])
    zli = os.path.join(src, "zli")
    if not os.path.isfile(zli):
        run(["make", "-C", src, f"-j{os.cpu_count() or 2}", "zli"])
    if not os.path.isfile(zli):
        fail(f"OpenZL build finished but {zli} is missing")
    return zli


def check_tools(licmt, zli):
    for name, exe in (("licmt", licmt), ("zli", zli)):
        if not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
            fail(f"{name}: {exe} is not an executable file")
    out = subprocess.run([licmt, "--version"], capture_output=True, text=True).stdout.strip()
    log(f"licmt: {licmt}  ({out})")
    out = subprocess.run([zli, "--version"], capture_output=True, text=True)
    log(f"zli:   {zli}  ({(out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else '?'})")
    tests = os.path.join(ROOT, "licmt", "tests")
    if not os.path.isdir(tests):
        log(f"WARNING: {tests} not found, licmt conformance not checked")
        return
    env = dict(os.environ, LICMT=os.path.abspath(licmt))
    for t in ("selftest.py", "run_vectors.py"):           # bit compatibility with the reference bitstream
        run([sys.executable, os.path.join(tests, t)], env=env, cwd=tests)


# --------------------------------------------------------------- PyInstaller
def pyinstaller_args(licmt, zli, name, onefile=True, distpath=None, workpath=None):
    sep = os.pathsep
    args = [
        os.path.join(HERE, "rawarch_app.py"),
        "--onefile" if onefile else "--onedir", "--console", "--noconfirm", "--clean",
        "--name", name,
        "--paths", PROJECT,
        "--distpath", distpath or os.path.join(PROJECT, "dist"),
        "--workpath", workpath or WORK,
        "--specpath", workpath or WORK,
        "--add-binary", f"{os.path.abspath(licmt)}{sep}tools",
        "--add-binary", f"{os.path.abspath(zli)}{sep}tools",
        "--add-data", f"{os.path.join(PROJECT, 'README.md')}{sep}.",            # copied into every archive
        "--add-data", f"{os.path.join(PROJECT, 'CHANGELOG.md')}{sep}.",
        "--add-data", f"{os.path.join(PROJECT, 'rawarch_vendor', 'pidng', 'LICENSE')}{sep}rawarch_vendor/pidng",
        "--collect-submodules", "rawarch_vendor",
        # tifffile loads imagecodecs lazily, and imagecodecs loads each codec extension on first use (LZW, JPEG...)
        "--collect-submodules", "imagecodecs", "--hidden-import", "imagecodecs",
        "--hidden-import", "rawarch", "--hidden-import", "rawarch_gui",
        "--exclude-module", "tkinter", "--exclude-module", "matplotlib", "--exclude-module", "IPython",
    ]
    if os.name == "nt":
        # one file for both uses: from a terminal it is a normal console program; double-clicked, the console it
        # would own is hidden at once and only the GUI window shows
        args += ["--hide-console", "hide-early"]
    return args


def build(licmt, zli, name):
    import PyInstaller.__main__
    PyInstaller.__main__.run(pyinstaller_args(licmt, zli, name))
    out = os.path.join(PROJECT, "dist", name + EXE)
    if not os.path.isfile(out):
        fail(f"PyInstaller did not produce {out}")
    if SYSTEM == "macos":
        return bundle_macos(out)
    return out, out


def bundle_macos(exe):
    """Wraps PyInstaller's one-file executable in a Rawarch.app bundle (Finder opens the GUI; CLI arguments work
    from the executable inside Contents/MacOS)."""
    dist = os.path.join(PROJECT, "dist")
    app = os.path.join(dist, APP_NAME + ".app")
    if os.path.exists(app):
        shutil.rmtree(app)
    contents = os.path.join(app, "Contents")
    macos_dir = os.path.join(contents, "MacOS")
    resources = os.path.join(contents, "Resources")
    os.makedirs(macos_dir)
    os.makedirs(resources)
    target_exe = os.path.join(macos_dir, APP_NAME)
    shutil.move(exe, target_exe)
    os.chmod(target_exe, mode=0o755)
    info = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": APP_NAME,
        "CFBundleExecutable": APP_NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": APP_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version(),
        "CFBundleVersion": version(),
        "CFBundleSupportedPlatforms": ["MacOSX"],
        "LSApplicationCategoryType": "public.app-category.photography",
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
        "NSPrincipalClass": "NSApplication",
    }
    icon = os.path.join(HERE, APP_NAME + ".icns")
    if os.path.isfile(icon):
        shutil.copy2(icon, os.path.join(resources, APP_NAME + ".icns"))
        info["CFBundleIconFile"] = APP_NAME
    with open(os.path.join(contents, "Info.plist"), "wb") as f:
        plistlib.dump(info, f, sort_keys=False)
    with open(os.path.join(contents, "PkgInfo"), "w") as f:
        f.write("APPL????")
    # Ad-hoc signature: mandatory on Apple Silicon and enough for an app built locally (no quarantine).
    codesign = shutil.which("codesign") or "/usr/bin/codesign"
    run([codesign, "--force", "--sign", "-", app])
    run([codesign, "--verify", "--deep", "--strict", app])
    return target_exe, app


def build_appimage(licmt, zli):
    """Linux AppImage: a PyInstaller one-folder build (no unpacking at every start) in an AppDir with AppRun, a
    .desktop entry and the icon, packed by appimagetool (APPIMAGETOOL, else on PATH; see Dockerfile.linux)."""
    import PyInstaller.__main__
    tool = os.environ.get("APPIMAGETOOL") or shutil.which("appimagetool")
    if not tool:
        fail("appimagetool not found (set APPIMAGETOOL or put it on PATH; the Docker image has it)")
    appdir = os.path.join(WORK, "Rawarch.AppDir")
    shutil.rmtree(appdir, ignore_errors=True)
    lib = os.path.join(appdir, "usr", "lib")
    os.makedirs(lib)
    PyInstaller.__main__.run(pyinstaller_args(licmt, zli, "rawarch", onefile=False, distpath=lib,
                                              workpath=os.path.join(WORK, "onedir")))
    with open(os.path.join(appdir, "AppRun"), "w", newline="\n") as f:
        f.write('#!/bin/sh\nHERE="$(dirname "$(readlink -f "$0")")"\nexec "$HERE/usr/lib/rawarch/rawarch" "$@"\n')
    os.chmod(os.path.join(appdir, "AppRun"), 0o755)
    with open(os.path.join(appdir, "rawarch.desktop"), "w", newline="\n") as f:
        f.write("[Desktop Entry]\nType=Application\nName=Rawarch\n"
                "Comment=Compact archiving of camera RAW files with restore to DNG\n"
                "Exec=rawarch %F\nIcon=rawarch\nTerminal=false\nCategories=Graphics;Photography;\n")
    from PIL import Image
    with Image.open(os.path.join(HERE, APP_NAME + ".icns")) as im:          # opens the largest size
        im.convert("RGBA").resize((256, 256), Image.LANCZOS).save(os.path.join(appdir, "rawarch.png"))
    os.symlink("rawarch.png", os.path.join(appdir, ".DirIcon"))
    out = os.path.join(PROJECT, "dist", f"rawarch-{version()}-linux-{arch()}.AppImage")
    if os.path.exists(out):
        os.remove(out)
    run([tool, "--no-appstream", appdir, out], env=dict(os.environ, ARCH=platform.machine()))
    if not os.path.isfile(out):
        fail(f"appimagetool did not produce {out}")
    return out


# ---------------------------------------------------------------- smoke test
def smoke_test(exe):
    sys.path.insert(0, PROJECT); sys.path.insert(0, os.path.join(PROJECT, "tests"))
    import numpy as np, rawpy
    from test_end_to_end import synthetic_dng, XTRANS
    env = {k: v for k, v in os.environ.items() if k not in ("RAWARCH_LICMT", "RAWARCH_ZLI")}   # only the bundled tools

    def cli(*a, ok=True):
        r = subprocess.run([exe, *a], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        if ok and r.returncode != 0:
            fail(f"{os.path.basename(exe)} {' '.join(a)} -> exit {r.returncode}\n{r.stdout}\n{r.stderr}")
        return r

    v = cli("--version").stdout.strip()
    if version() not in v:
        fail(f"--version says {v!r}, expected {version()}")
    log(f"--version: {v}")
    if SYSTEM == "macos":
        app = os.path.dirname(os.path.dirname(os.path.dirname(exe)))
        if not app.endswith(".app"):
            fail(f"macOS executable is not inside an .app bundle: {exe}")
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
            info = plistlib.load(f)
        if info.get("CFBundleShortVersionString") != version() or info.get("CFBundleExecutable") != APP_NAME:
            fail(f"unexpected Info.plist: {info}")
        log(f"ok  {os.path.basename(app)} bundle ({info.get('CFBundleIdentifier')})")
    td = tempfile.mkdtemp(prefix="rawarch-smoke-")
    try:
        for kind, kw in (("bayer", {}), ("xtrans", {"h": 500, "w": 760, "pattern": XTRANS})):
            src, raw = synthetic_dng(os.path.join(td, kind), **kw)
            with rawpy.imread(src) as rp:
                orig = rp.raw_image_visible.copy()
            for codec in ("openzl", "licmt"):
                for mode in ("lossless", "q025"):
                    tag = f"{kind}-{codec}-{mode}"
                    arc, dng = os.path.join(td, tag), os.path.join(td, tag + "-dng")
                    cli("archive", src, "-o", arc, "--codec", codec, "--mode", mode, "-j", "2")
                    rawa = os.path.join(arc, kind + ".rawa")
                    cli("verify", rawa)
                    cli("restore", rawa, "-o", dng)
                    with rawpy.imread(os.path.join(dng, os.listdir(dng)[0])) as rp:
                        back = rp.raw_image_visible.copy()
                    man = json.loads(cli("info", rawa).stdout)
                    if man["payload"]["codec"] != codec or man["mode"] != mode:
                        fail(f"{tag}: manifest says {man['payload']['codec']} / {man['mode']} {man.get('fallback', '')}")
                    if mode == "lossless" and not np.array_equal(back, orig):
                        fail(f"{tag}: restored pixels differ from the original")
                    if back.shape != orig.shape:
                        fail(f"{tag}: restored shape {back.shape}, expected {orig.shape}")
                    log(f"ok  {tag}")
        # --progress json, as the GUI runs it
        r = cli("archive", os.path.join(td, "bayer.dng"), "-o", os.path.join(td, "json"), "--progress", "json")
        events = [json.loads(s)["event"] for s in r.stdout.splitlines() if s.startswith("{")]
        if events[:2] != ["start", "file"] or "done" not in events or events[-1] != "summary":
            fail(f"--progress json: unexpected events {events}")
        log("ok  --progress json")
        # a lossy file whose noise cannot be measured falls back to lossless: a uniform scene has one level only
        flat = os.path.join(td, "flat")
        synthetic_dng(flat, 128, 192, level=2000)
        r = cli("archive", flat + ".dng", "-o", os.path.join(td, "fb"), "--mode", "q050")
        man = json.loads(cli("info", os.path.join(td, "fb", "flat.rawa")).stdout)
        if man["mode"] != "lossless" or man.get("fallback", {}).get("requested_mode") != "q050":
            fail(f"fallback to lossless did not happen: mode {man['mode']}, {r.stderr}")
        log("ok  fallback to lossless")
        # TIFF sources: LZW and floating-point predictor need the bundled imagecodecs
        import tifffile
        rng = np.random.default_rng(4)
        for name, data, kw in (("lzw16", rng.integers(0, 4096, (120, 160, 3), dtype=np.uint16), {"compression": "lzw", "predictor": 2}),
                               ("float32", rng.normal(0.02, 0.003, (120, 160)).astype(np.float32), {"compression": "zlib", "predictor": 3})):
            src = os.path.join(td, name + ".tif")
            tifffile.imwrite(src, data, **kw)
            cli("archive", src, "-o", os.path.join(td, "tif"), "--thumbs")
            cli("restore", os.path.join(td, "tif", name + ".rawa"), "-o", os.path.join(td, "tif-back"))
            if not np.array_equal(tifffile.imread(os.path.join(td, "tif-back", name + ".tif")), data):
                fail(f"TIFF {name}: restored pixels differ from the original")
            log(f"ok  tiff {name}")
    finally:
        shutil.rmtree(td, ignore_errors=True)
    # GUI: starts and keeps running (offscreen: nothing is shown); killed after a few seconds.
    # PyInstaller one-file apps run the GUI in a child process: start a new process group and kill the whole group,
    # otherwise the GUI survives the test (and a later Homebrew preflight sees "Rawarch.app is running").
    p = subprocess.Popen([exe], env=dict(env, QT_QPA_PLATFORM="offscreen"), stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(12)
    if p.poll() is not None:
        fail(f"the GUI exited at once (code {p.returncode}):\n{p.stdout.read().decode('utf-8', 'replace')}")
    if os.name == "nt":                                   # no process groups: kill the whole tree with taskkill
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        p.wait()
        log("ok  GUI starts")
        return
    try:
        os.killpg(p.pid, signal.SIGTERM)
        p.wait(timeout=10)
    except ProcessLookupError:
        pass
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
    log("ok  GUI starts")


def main():
    ap = argparse.ArgumentParser(description="Build rawarch as a single executable for this system")
    ap.add_argument("--licmt", help="licmt executable to bundle (default: ../dist/<system>/, else built)")
    ap.add_argument("--zli", help="zli (OpenZL CLI) to bundle (default: ../dist/<system>/, else downloaded/built)")
    ap.add_argument("--no-test", action="store_true", help="skip the smoke test of the built executable")
    ap.add_argument("--appimage", action="store_true", help="Linux: also build an AppImage (needs appimagetool)")
    a = ap.parse_args()
    if a.appimage and SYSTEM != "linux":
        fail("--appimage is for Linux only")
    name = APP_NAME if SYSTEM == "macos" else f"rawarch-{version()}-{SYSTEM}-{arch()}"
    licmt, zli = find_licmt(a.licmt), find_zli(a.zli)
    for t in (licmt, zli):
        if os.name != "nt" and not os.access(t, os.X_OK):
            os.chmod(t, os.stat(t).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    check_tools(licmt, zli)
    exe, artifact = build(licmt, zli, name)
    if not a.no_test:
        smoke_test(exe)
    digest = sha256(exe)
    if os.path.isdir(artifact):
        size = sum(os.path.getsize(os.path.join(dp, fn)) for dp, _, fns in os.walk(artifact) for fn in fns)
        rel = os.path.relpath(exe, os.path.dirname(artifact))
        with open(artifact + ".sha256", "w") as f:
            f.write(f"{digest}  {rel}\n")
    else:
        size = os.path.getsize(artifact)
        with open(artifact + ".sha256", "w") as f:
            f.write(f"{digest}  {os.path.basename(artifact)}\n")
    log(f"done: {artifact}  ({size / 1e6:.0f} MB, sha256 {digest})")
    if a.appimage:
        img = build_appimage(licmt, zli)
        if not a.no_test:
            smoke_test(img)
        digest = sha256(img)
        with open(img + ".sha256", "w") as f:
            f.write(f"{digest}  {os.path.basename(img)}\n")
        log(f"done: {img}  ({os.path.getsize(img) / 1e6:.0f} MB, sha256 {digest})")


if __name__ == "__main__":
    main()
