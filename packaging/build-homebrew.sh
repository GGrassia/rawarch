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
"$python" -m pip install --no-cache-dir --isolated --target "$site" -r "$here/requirements-build.txt"
export PYTHONPATH="$site"
"$python" "$here/build.py" --licmt "$licmt" --zli "$zli"

# The app is self-contained: drop the build dependencies and PyInstaller work tree from Caskroom.
rm -rf "$base" "$project/build/pyinstaller-macos"
