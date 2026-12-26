# Thin PowerShell wrapper for scripts/run_full_tests.py.
# Prefers .venv-pypsa\Scripts\python.exe, falling back to `python` on PATH,
# forwards all arguments verbatim, and propagates the runner's exit code.
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$venvPython = Join-Path $repoRoot '.venv-pypsa\Scripts\python.exe'
$runnerScript = Join-Path $PSScriptRoot 'run_full_tests.py'

if (Test-Path $venvPython) {
    $pythonExe = $venvPython
} else {
    $pythonExe = 'python'
}

& $pythonExe $runnerScript @args
exit $LASTEXITCODE
