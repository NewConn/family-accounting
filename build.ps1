#requires -Version 5.1
[CmdletBinding()]
param([string]$ReleaseName="家庭记账-0.3-Windows-x64")
$ErrorActionPreference="Stop"
Set-Location -LiteralPath $PSScriptRoot
if ($ReleaseName -notmatch '^[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9_.\-\u4e00-\u9fff]*$') {throw "Invalid release name"}
$env:PYTHONUTF8="1"
$env:UV_LINK_MODE="copy"
$env:QT_QPA_PLATFORM="offscreen"
uv sync --locked --system-certs
if ($LASTEXITCODE) {throw "Dependency sync failed"}
$python=Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$marker=Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$area=Join-Path $PSScriptRoot "build\$marker"
$target=Join-Path $area "bundle"
New-Item -ItemType Directory -Path $target -Force | Out-Null
& $python -c "from PySide6.QtWidgets import QApplication; from main import make_icon; import sys; a=QApplication([]); assert make_icon().pixmap(128,128).save(sys.argv[1])" "$area\ledger.ico"
if ($LASTEXITCODE) {throw "Icon failed"}
& $python -m PyInstaller --noconfirm --onedir --windowed --noupx --name "家庭记账" --icon "$area\ledger.ico" --distpath "$area\dist" --workpath "$area\work" --specpath $area --log-level WARN --exclude-module tkinter --exclude-module pytest --exclude-module PySide6.QtNetwork --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick "$PSScriptRoot\main.py"
if ($LASTEXITCODE) {throw "Build failed"}
Move-Item -LiteralPath "$area\dist\家庭记账" -Destination "$target\app"
Copy-Item -LiteralPath "$PSScriptRoot\使用说明.txt" -Destination $target
$bundleFiles=Get-ChildItem -LiteralPath $target -File -Recurse
if ($bundleFiles | Where-Object { $_.Extension -in '.xlsx','.csv','.db','.db-wal','.db-shm' -or $_.Name -in 'config.json','当前.json','preferences.json' }) {throw "Unexpected user data in bundle"}
$validation=Join-Path $area '中文路径 启动验证'
$oldPath=$env:PATH
try {
    $env:PATH="$env:SystemRoot\System32;$env:SystemRoot"
    $env:QT_QPA_PLATFORM="windows"
    $process=Start-Process -FilePath "$target\app\家庭记账.exe" -WorkingDirectory $area -ArgumentList @('--smoke-test','--data-dir',('"{0}"' -f $validation)) -PassThru -WindowStyle Hidden
} finally {
    $env:PATH=$oldPath
}
if (-not $process.WaitForExit(30000) -or $process.ExitCode -ne 0) {throw "Application smoke test failed"}
New-Item -ItemType Directory -Path "$PSScriptRoot\dist" -Force | Out-Null
$release=Join-Path $PSScriptRoot "dist\$ReleaseName"
if ((Test-Path -LiteralPath $release) -or (Test-Path -LiteralPath "$release.zip")) { $release="$release-$marker" }
Move-Item -LiteralPath $target -Destination $release
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($release,"$release.zip",[System.IO.Compression.CompressionLevel]::Optimal,$true,[System.Text.Encoding]::UTF8)
Get-Item -LiteralPath "$release.zip" | Select-Object FullName,Length
