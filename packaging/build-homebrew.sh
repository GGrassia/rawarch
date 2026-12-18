#!/usr/bin/env bash
# Builds dist/Rawarch.app from this source tree, for the Homebrew cask preflight step.
# Usage: packaging/build-homebrew.sh PYTHON LICMT ZLI [EXPAT_LIB_DIR]
# All build files and caches stay inside build/homebrew (the cask sandbox only allows writing the staged tree).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
project="$(dirname "$here")"
python="${1:-python3.12}"
licmt="${2:-licmt}"
zli="${3:-zli}"

# Python's pyexpat links the system libexpat, which on some macOS versions lacks symbols the
# Homebrew Python bottle was built against. Prefer Homebrew's expat when it is present.
expat_lib="${4:-}"
if [ -z "$expat_lib" ]; then
    for candidate in /opt/homebrew/opt/expat/lib /usr/local/opt/expat/lib; do
        if [ -d "$candidate" ]; then expat_lib="$candidate"; break; fi
    done
fi
if [ -n "$expat_lib" ] && [ -d "$expat_lib" ]; then
    export DYLD_LIBRARY_PATH="$expat_lib${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
fi

if /usr/bin/pgrep -x Rawarch >/dev/null 2>&1; then
    echo "Rawarch.app is running. Quit it (Cmd-Q), then run the Homebrew command again." >&2
    exit 1
fi

base="$project/build/homebrew"
rm -rf "$base"
mkdir -p "$base/home" "$base/tmp" "$base/cache" "$base/pip-cache" "$base/site"
export HOME="$base/home"
export TMPDIR="$base/tmp"
export XDG_CACHE_HOME="$base/cache"
export PIP_CACHE_DIR="$base/pip-cache"
export PIP_CONFIG_FILE=/dev/null
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONHOME PYTHONPATH PYTHONUSERBASE
export PYTHONNOUSERSITE=1

# Some Macs/VMs report an empty macOS version from platform.mac_ver(): pip's
# packaging.tags and PyInstaller crash parsing it, so make Python report a real one
# for every build command (pip included).
shim="$base/shim"
mkdir -p "$shim"
cat > "$shim/sitecustomize.py" <<'EOF'
import platform
import subprocess

_original_mac_ver = platform.mac_ver


def _mac_ver():
    release, versioninfo, machine = _original_mac_ver()
    if not release:
        try:
            release = subprocess.check_output(
                ["/usr/bin/sw_vers", "-productVersion"], text=True
            ).strip()
        except Exception:
            pass
        if not release:
            release = "14.0"
    if not machine:
        machine = platform.machine()
    return release, versioninfo, machine


platform.mac_ver = _mac_ver
EOF

# Download the pinned wheels and unpack them into a private directory. This avoids `venv`/ensurepip
# (which can fail in the cask sandbox) and pip's `install` command (which can fail importing its own
# wheel installer on some Python installations).
site="$base/site"
wheels="$base/wheels"
mkdir -p "$site" "$wheels"
# --use-deprecated=legacy-certs: avoid pip's macOS truststore backend; certifi works everywhere.
PYTHONPATH="$shim" "$python" -m pip download --no-cache-dir --isolated --use-deprecated=legacy-certs \
    --only-binary=:all: --dest "$wheels" --requirement "$here/requirements-build.txt"
PYTHONPATH="$shim" "$python" - "$wheels" "$site" <<'PY'
import os, pathlib, sys, zipfile

wheels, site = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
count = 0
for wheel in sorted(wheels.glob("*.whl")):
    with zipfile.ZipFile(wheel) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = pathlib.PurePosixPath(info.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise SystemExit(f"unsafe path in {wheel.name}: {info.filename}")
            dest = site / info.filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(dest, "wb") as dst:
                dst.write(src.read())
            mode = (info.external_attr >> 16) & 0o777
            if mode:
                os.chmod(dest, mode | 0o600)
    count += 1
print(f"unpacked {count} wheels into {site}", flush=True)
PY
export PYTHONPATH="$site:$shim"
"$python" "$here/build.py" --licmt "$licmt" --zli "$zli"

# The app is self-contained: drop the build dependencies and PyInstaller work tree from Caskroom.
rm -rf "$base" "$project/build/pyinstaller-macos"
