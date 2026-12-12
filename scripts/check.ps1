# Runs ruff, the private-data check and pytest in a python:3.14 container.
# Home Assistant tests do not run on Windows (QAS-01). Extra arguments go to
# pytest, e.g. `scripts/check.ps1 -k config_flow`.
$repo = Split-Path -Parent $PSScriptRoot
docker run --rm `
    -v "${repo}:/src" `
    -v skoda-analytics-venv:/venv `
    -w /src `
    -e PYTHONDONTWRITEBYTECODE=1 `
    python:3.14 bash scripts/check.sh -p no:cacheprovider @args
exit $LASTEXITCODE
