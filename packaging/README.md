# Single-file executables

One file per system, with Python, the libraries, the GUI, `licmt` and `zli` inside. On macOS the file is wrapped in
`Rawarch.app` (an app bundle with the same single-file executable inside `Contents/MacOS/`): double-click it (or put
it in `/Applications`) for the GUI. Run without arguments for the GUI; with a command for the CLI:

```
rawarch-1.3.1-windows-x64.exe                                  # GUI
rawarch-1.3.1-windows-x64.exe archive PHOTOS -o ARCHIVE --mode q025
rawarch-1.3.1-linux-x64 verify ARCHIVE
Rawarch.app/Contents/MacOS/Rawarch verify ARCHIVE             # macOS, from a terminal
```

## Building

PyInstaller does not cross-compile: each system is built on that system (Linux also through Docker).

| Target | Command | Needs |
|---|---|---|
| Windows x64 | `powershell -ExecutionPolicy Bypass -File packaging\build-windows.ps1` | Python 3.12 (uv or the `py` launcher) |
| Linux x64, from Windows | `powershell -ExecutionPolicy Bypass -File packaging\build-linux-docker.ps1` | Docker Desktop (Linux containers) |
| Linux x64, from Linux/macOS | `bash packaging/build-linux-docker.sh` | Docker |
| Linux or macOS, natively | `bash packaging/build-unix.sh` | Python 3.12, C/C++ compiler, make, cmake, git |

Results go to `dist/` in the rawarch project: `Rawarch.app` on macOS, `rawarch-<version>-<system>-<arch>[.exe]` on
Windows/Linux, and a `.sha256` file (on macOS the hash of the executable inside the bundle). Options, passed through by
every script: `--licmt PATH`, `--zli PATH` (tools to bundle), `--no-test`, and on Linux `--appimage`, which also
builds `rawarch-<version>-linux-<arch>.AppImage` (step 7 below).

`packaging/build-homebrew.sh` is the smaller entry point used by the Homebrew cask in
[GGrassia/homebrew-tap](https://github.com/GGrassia/homebrew-tap): it installs the pinned build requirements into a
private directory, calls `build.py`, and removes its build files. It takes the Python, licmt and zli paths as
arguments, plus optionally the Homebrew `expat` lib directory (used to avoid the system libexpat on older macOS).

What `build.py` does:

1. **Tools.** `licmt` and `zli` from `--licmt`/`--zli`, else `../dist/<system>/` (next to the rawarch project). If
   missing: licmt is compiled from `../licmt` with its Makefile (Linux/macOS; on Windows build it with
   `build-windows.bat` first); zli is downloaded on Windows (official OpenZL v0.3.0 binary, SHA-256 checked) or
   compiled from the v0.3.0 sources on Linux/macOS (git + make; OpenZL's xgboost dependency needs cmake).
2. **licmt conformance.** licmt's `selftest.py` and `run_vectors.py` must pass: archives made with this build have to
   decode bit for bit on every other system.
3. **PyInstaller `--onefile`**, versions pinned in `requirements-build.txt` (PySide6-Essentials only: QtCore, QtGui,
   QtWidgets).
4. **macOS bundle.** The one-file executable is wrapped in `Rawarch.app` (`Contents/MacOS/Rawarch`), with an
   `Info.plist` and an ad-hoc signature. If `packaging/Rawarch.icns` exists, it becomes the app icon.
5. **Smoke test of the built file**, with only the bundled tools: `--version`; archive, verify and restore of
   synthetic Bayer and X-Trans DNGs with both codecs, lossless (pixels compared) and q025; `--progress json` (what
   the GUI uses); a forced fallback to lossless; the GUI starts and stays up (Qt offscreen platform, nothing shown).
6. **SHA-256** next to the executable (on macOS next to `Rawarch.app`).
7. **AppImage** (Linux, `--appimage`). A PyInstaller one-folder build in an AppDir with `AppRun`, a desktop entry and a
   256 px icon made from `Rawarch.icns`, packed by `appimagetool` (`$APPIMAGETOOL`, or on `PATH`; the Docker image
   has appimagetool 1.9.1, SHA-256 checked). appimagetool downloads the AppImage runtime itself. The AppImage goes
   through the same smoke test and gets its own `.sha256`.

## Notes per system

- **Windows.** A console program whose console is hidden at once when it is double-clicked (PyInstaller
  `--hide-console hide-early`): from a terminal it behaves like any CLI, from Explorer only the GUI window shows.
  The file is not code-signed: SmartScreen may warn the first time ("More info" → "Run anyway").
- **Linux.** Built on Ubuntu 22.04 (glibc 2.35): runs on Ubuntu 22.04+, Debian 12+, Fedora 35+ and similar x86-64
  systems. The GUI needs the usual X11/Wayland libraries of a desktop install; on minimal systems Qt may ask for
  `libxcb-cursor0` (`sudo apt install libxcb-cursor0`). The CLI works without a display. The AppImage starts faster
  (nothing to unpack); it needs FUSE 2 (`libfuse2`), or run it with `--appimage-extract-and-run`.
- **macOS.** `bash packaging/build-unix.sh` on the Mac builds licmt and zli there, then `dist/Rawarch.app` with a
  single-file executable inside and an ad-hoc signature. If `packaging/Rawarch.icns` exists it is used as the icon.
  Built locally it has no quarantine attribute and opens normally; if a `.app` is downloaded from the internet,
  Gatekeeper blocks it on first launch unless it is signed with a Developer ID certificate and notarized. The app
  runs on the architecture it was built on (arm64 on Apple Silicon, x86-64 on Intel).
- **Start-up.** A single file unpacks itself to a temporary folder at every start, so it takes a few seconds before
  anything happens (the GUI runs each job as a second copy of itself, which unpacks again). The installed Python
  version has no such delay.
- **Long-term archives.** Keep the executable you archived with, its `.sha256` and the sources together with the
  archives: it contains the exact `licmt` and `zli` that wrote them.
