$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "=== 1/4 Building AirDesk.exe GUI ==="
powershell -ExecutionPolicy Bypass -File "$Root\build.ps1"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== 2/4 Checking PyInstaller ==="
$prevPref = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$null = python -c "import PyInstaller" 2>&1
$hasPyInstaller = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = $prevPref
if (-not $hasPyInstaller) {
    Write-Host "Installing PyInstaller..."
    python -m pip install --upgrade pyinstaller
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "=== 3/4 Bundling Python CV engine (airdesk_engine.exe) ==="
$PyArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--console",
    "--name", "airdesk_engine",
    "--collect-all", "mediapipe",
    "--collect-all", "cv2",
    "--hidden-import", "win32com.client",
    "--hidden-import", "pythoncom"
)
if (Test-Path "airdesk.ico") {
    $PyArgs += @("--icon", "airdesk.ico")
}
$PyArgs += "airdesk.py"

python @PyArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== 4/4 Assembling dist\AirDesk-Windows & ZIP ==="
$OutDir = Join-Path $Root "dist\AirDesk-Windows"
$ZipPath = Join-Path $Root "dist\AirDesk-Windows.zip"
if (Test-Path $OutDir) { Remove-Item $OutDir -Recurse -Force }
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
New-Item -ItemType Directory -Path $OutDir -Force | Out-Null

Copy-Item "$Root\AirDesk.exe" "$OutDir\" -Force
Copy-Item "$Root\dist\airdesk_engine.exe" "$OutDir\" -Force
foreach ($asset in @("airdesk.ico", "airdesk_icon.png", "face_landmarker.task", "hand_landmarker.task", "README.md")) {
    if (Test-Path "$Root\$asset") {
        Copy-Item "$Root\$asset" "$OutDir\" -Force
    }
}

Compress-Archive -Path "$OutDir\*" -DestinationPath $ZipPath -Force
Write-Host ""
Write-Host "Done! Windows package ready:"
Write-Host "  Folder: $OutDir"
Write-Host "  Zip:    $ZipPath"
