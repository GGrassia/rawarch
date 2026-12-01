#!/usr/bin/env bash
# Builds the single-file executable of rawarch (CLI + GUI, licmt and zli inside) on Linux or macOS:
#     bash packaging/build-unix.sh [--licmt PATH] [--zli PATH] [--no-test]
# Result: dist/rawarch-<version>-<linux|macos>-<arch> and its .sha256, in the rawarch project.
# Needs Python 3.12 (uv, or python3.12 on PATH), a C/C++ compiler, make, cmake and git (licmt and zli are compiled
# when ../dist/<system>/ does not have them). Extra arguments go to build.py.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
system="$( [ "$(uname -s)" = Darwin ] && echo macos || echo linux )"
venv="$here/../build/venv-$system"
if command -v uv >/dev/null; then
    [ -x "$venv/bin/python" ] || uv venv -p 3.12 "$venv"
    uv pip install --python "$venv/bin/python" -r "$here/requirements-build.txt"
else
    [ -x "$venv/bin/python" ] || "${PYTHON:-python3.12}" -m venv "$venv"
    "$venv/bin/python" -m pip install -r "$here/requirements-build.txt"
fi
exec "$venv/bin/python" "$here/build.py" "$@"
