# Single-file executables

One file per system, with Python, the libraries, the GUI, `licmt` and `zli` inside. Run without arguments (or
double-click) for the GUI; with a command for the CLI:

```
rawarch-1.2.0-windows-x64.exe                                  # GUI
rawarch-1.2.0-windows-x64.exe archive PHOTOS -o ARCHIVE --mode q025
rawarch-1.2.0-linux-x64 verify ARCHIVE
```

## Building

PyInstaller does not cross-compile: each system is built on that system (Linux also through Docker).

| Target | Command | Needs |
|---|---|---|
| Windows x64 | `powershell -ExecutionPolicy Bypass -File packaging\build-windows.ps1` | Python 3.12 (uv or the `py` launcher) |
| Linux x64, from Windows | `powershell -ExecutionPolicy Bypass -File packaging\build-linux-docker.ps1` | Docker Desktop (Linux containers) |
| Linux x64, from Linux/macOS | `bash packaging/build-linux-docker.sh` | Docker |
| Linux or macOS, natively | `bash packaging/build-unix.sh` | Python 3.12, C/C++ compiler, make, cmake, git |

Results go to `dist/` in the rawarch project: `rawarch-<version>-<system>-<arch>[.exe]` and a `.sha256` file.
Options, passed through by every script: `--licmt PATH`, `--zli PATH` (tools to bundle), `--no-test`.

What `build.py` does:

1. **Tools.** `licmt` and `zli` from `--licmt`/`--zli`, else `../dist/<system>/` (next to the rawarch project). If
   missing: licmt is compiled from `../licmt` with its Makefile (Linux/macOS; on Windows build it with
   `build-windows.bat` first); zli is downloaded on Windows (official OpenZL v0.3.0 binary, SHA-256 checked) or
   compiled from the v0.3.0 sources on Linux/macOS (git + make; OpenZL's xgboost dependency needs cmake).
2. **licmt conformance.** licmt's `selftest.py` and `run_vectors.py` must pass: archives made with this build have to
   decode bit for bit on every other system.
3. **PyInstaller `--onefile`**, versions pinned in `requirements-build.txt` (PySide6-Essentials only: QtCore, QtGui,
   QtWidgets).
4. **Smoke test of the built file**, with only the bundled tools: `--version`; archive, verify and restore of
   synthetic Bayer and X-Trans DNGs with both codecs, lossless (pixels compared) and q025; `--progress json` (what
   the GUI uses); a forced fallback to lossless; the GUI starts and stays up (Qt offscreen platform, nothing shown).
5. **SHA-256** next to the executable.

## Notes per system

- **Windows.** A console program whose console is hidden at once when it is double-clicked (PyInstaller
  `--hide-console hide-early`): from a terminal it behaves like any CLI, from Explorer only the GUI window shows.
  The file is not code-signed: SmartScreen may warn the first time ("More info" → "Run anyway").
- **Linux.** Built on Ubuntu 22.04 (glibc 2.35): runs on Ubuntu 22.04+, Debian 12+, Fedora 35+ and similar x86-64
  systems. The GUI needs the usual X11/Wayland libraries of a desktop install; on minimal systems Qt may ask for
  `libxcb-cursor0` (`sudo apt install libxcb-cursor0`). The CLI works without a display.
- **macOS.** `bash packaging/build-unix.sh` on the Mac: builds licmt and zli there, then a single-file Unix
  executable (Terminal; no `.app` bundle). Not code-signed or notarized: Gatekeeper blocks it the first time
  (`xattr -d com.apple.quarantine rawarch-…-macos-arm64`, or right-click → Open). The executable runs on the
  architecture it was built on (arm64 or x86-64).
- **Start-up.** A single file unpacks itself to a temporary folder at every start, so it takes a few seconds before
  anything happens (the GUI runs each job as a second copy of itself, which unpacks again). The installed Python
  version has no such delay.
- **Long-term archives.** Keep the executable you archived with, its `.sha256` and the sources together with the
  archives: it contains the exact `licmt` and `zli` that wrote them.
