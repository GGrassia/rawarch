#!/usr/bin/env bash
# Builds the Linux single-file executable inside Docker (Ubuntu 22.04), from Linux or macOS:
#     bash packaging/build-linux-docker.sh [--licmt PATH] [--zli PATH] [--no-test]
# Paths given to --licmt/--zli are seen from inside the container: the raw-archive folder is mounted at /src.
# Result: dist/rawarch-<version>-linux-x64 and its .sha256, in the rawarch project.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"                    # raw-archive/: rawarch, licmt and dist side by side
docker build --platform linux/amd64 -t rawarch-build-linux -f "$here/Dockerfile.linux" "$here"
docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "$root:/src" -w /src/rawarch rawarch-build-linux /opt/venv/bin/python packaging/build.py "$@"
