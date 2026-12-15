#!/usr/bin/env bash
# Builds dist/Rawarch.app from this source tree, for the Homebrew cask preflight step.
# Usage: packaging/build-homebrew.sh PYTHON LICMT ZLI
# All build files and caches stay inside build/homebrew (the cask sandbox only allows writing the staged tree).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
project="$(dirname "$here")"
python="${1:-python3.12}"
licmt="${2:-licmt}"
zli="${3:-zli}"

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

# Install the build dependencies into a private directory instead of a venv: creating a venv runs
# ensurepip, which can fail inside the Homebrew cask sandbox/depending on the Python install.
site="$base/site"
# --use-deprecated=legacy-certs: pip's default macOS truststore backend crashes when
# platform.mac_ver() returns an empty version (seen in VMs); certifi works everywhere.
"$python" -m pip install --no-cache-dir --isolated --use-deprecated=legacy-certs \
    --target "$site" --requirement "$here/requirements-build.txt"
# PyInstaller reads platform.mac_ver()[0] at import; on some Macs (e.g. VMs) it returns an
# empty version, so make sure Python reports one (also protects other build tools).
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
export PYTHONPATH="$site:$shim"
"$python" "$here/build.py" --licmt "$licmt" --zli "$zli"

# The app is self-contained: drop the build dependencies and PyInstaller work tree from Caskroom.
rm -rf "$base" "$project/build/pyinstaller-macos"
