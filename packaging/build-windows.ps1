# Builds the single-file Windows executable of rawarch (CLI + GUI, licmt and zli inside):
#     powershell -ExecutionPolicy Bypass -File packaging\build-windows.ps1 [--licmt PATH] [--zli PATH] [--no-test]
# Result: dist\rawarch-<version>-windows-x64.exe and its .sha256, in the rawarch project.
# Needs Python 3.12 (uv, or the py launcher). Extra arguments go to build.py.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$venv = Join-Path (Split-Path -Parent $here) "build\venv-windows"
$py = Join-Path $venv "Scripts\python.exe"
if (Get-Command uv -ErrorAction SilentlyContinue) {
    if (-not (Test-Path $py)) { uv venv -p 3.12 $venv; if ($LASTEXITCODE) { exit $LASTEXITCODE } }
    uv pip install --python $py -r (Join-Path $here "requirements-build.txt")
} else {
    if (-not (Test-Path $py)) { py -3.12 -m venv $venv; if ($LASTEXITCODE) { exit $LASTEXITCODE } }
    & $py -m pip install -r (Join-Path $here "requirements-build.txt")
}
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& $py (Join-Path $here "build.py") @args
exit $LASTEXITCODE
