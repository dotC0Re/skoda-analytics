# Runs ruff, the private-data check and pytest in a python:3.14 container, and
# the tests of the page's functions in a node:26 container.
# Home Assistant tests do not run on Windows (QAS-01). Extra arguments go to
# pytest, e.g. `scripts/check.ps1 -k config_flow`.
# In a git worktree the shared repository is mounted read-only, so nothing in
# the container can change its configuration; the denylist comes from the main
# checkout, read-only as well.
$repo = Split-Path -Parent $PSScriptRoot
$worktree = @()
$dotgit = Join-Path $repo ".git"
if (Test-Path $dotgit -PathType Leaf) {
    $gitdir = ((Get-Content $dotgit -Raw) -replace '^gitdir:\s*', '').Trim()
    $common = (Resolve-Path (Join-Path $gitdir (Get-Content (Join-Path $gitdir "commondir") -Raw).Trim())).Path
    $name = Split-Path -Leaf $gitdir
    $worktree += @("-v", "${common}:/repo.git:ro", "-e", "GIT_DIR=/repo.git/worktrees/$name", "-e", "GIT_WORK_TREE=/src")
    $denylist = Join-Path (Split-Path -Parent $common) ".private-denylist"
    if (Test-Path $denylist) { $worktree += @("-v", "${denylist}:/src/.private-denylist:ro") }
}
docker run --rm `
    -v "${repo}:/src" `
    @worktree `
    -v skoda-analytics-venv:/venv `
    -w /src `
    -e PYTHONDONTWRITEBYTECODE=1 `
    python:3.14 bash scripts/check.sh -p no:cacheprovider @args
$python = $LASTEXITCODE
docker run --rm -v "${repo}:/src:ro" -w /src node:26 node --test --test-reporter=dot tests/frontend/
if ($python) { exit $python }
exit $LASTEXITCODE
