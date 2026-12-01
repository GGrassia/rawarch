# Builds the Linux single-file executable from Windows, inside Docker (Docker Desktop, Linux containers):
#     powershell -ExecutionPolicy Bypass -File packaging\build-linux-docker.ps1 [--licmt PATH] [--zli PATH] [--no-test]
# Paths given to --licmt/--zli are seen from inside the container: the raw-archive folder is mounted at /src.
# Result: dist\rawarch-<version>-linux-x64 and its .sha256, in the rawarch project.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent (Split-Path -Parent $here)      # raw-archive\: rawarch, licmt and dist side by side
docker build --platform linux/amd64 -t rawarch-build-linux -f (Join-Path $here "Dockerfile.linux") $here
if ($LASTEXITCODE) { exit $LASTEXITCODE }
docker run --rm --platform linux/amd64 -v "${root}:/src" -w /src/rawarch rawarch-build-linux `
    /opt/venv/bin/python packaging/build.py @args
exit $LASTEXITCODE
