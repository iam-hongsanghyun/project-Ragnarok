# Rebuild the committed web app at .\build (the copy serve.* and the backend
# serve to npm-less machines). Run after frontend changes, then commit .\build.
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$FE = 'frontend\Ragnarok_default'

Push-Location $FE
if (-not (Test-Path 'node_modules')) { npm install --no-audit --no-fund }
$env:GENERATE_SOURCEMAP = 'false'
npm run build
if ($LASTEXITCODE -ne 0) { Pop-Location; throw 'Web build failed.' }
Pop-Location

if (Test-Path '.\build') { Remove-Item -Recurse -Force '.\build' }
Copy-Item -Recurse (Join-Path $FE 'build') '.\build'

# Stamp build/.src_hash with the same CR-stripped MD5 as scripts/frontend_src_hash.sh.
$py = if (Test-Path '.\.venv-pypsa\Scripts\python.exe') { '.\.venv-pypsa\Scripts\python.exe' } else { 'python' }
$srcHash = & $py -c "import sys; sys.path.insert(0, 'scripts'); from pathlib import Path; import run_full_tests as r; print(r.compute_frontend_src_hash_python(Path('frontend/Ragnarok_default')))"
if ($LASTEXITCODE -ne 0 -or -not $srcHash) { throw 'Failed to compute build/.src_hash.' }
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'build\.src_hash'), "$($srcHash.Trim())`n", [System.Text.UTF8Encoding]::new($false))
Write-Host "Refreshed .\build (src_hash=$($srcHash.Trim())) - commit it to update the deployed web app."
