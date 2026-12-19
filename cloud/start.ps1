$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$out = Join-Path $root 'output/fit-release'
foreach ($name in 'station.json','frozen/scripts/automation/batch.py','frozen/blender/vehicle-library/library.json','frozen/SVG') {
    if (-not (Test-Path -LiteralPath (Join-Path $out $name))) { throw "Missing $name" }
}
if (-not (Test-Path -LiteralPath "$HOME/.fit-station")) { throw 'Station is not paired' }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
Start-Process -FilePath (Get-Command python.exe).Source -WorkingDirectory $root -ArgumentList '-X utf8 cloud/relay.py' -WindowStyle Hidden -RedirectStandardOutput "$out/$stamp.log" -RedirectStandardError "$out/$stamp.err" -PassThru

