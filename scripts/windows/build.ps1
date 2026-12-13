$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = (Resolve-Path (Join-Path $ScriptDir "..\..")).Path
Set-Location $Root

$csc = Get-ChildItem "C:\Windows\Microsoft.NET\Framework64\v4.*\csc.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending |
    Select-Object -First 1 -ExpandProperty FullName

if (-not $csc) {
    $csc = Get-ChildItem "C:\Windows\Microsoft.NET\Framework\v4.*\csc.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending |
        Select-Object -First 1 -ExpandProperty FullName
}

if (-not $csc) {
    throw "Could not locate .NET Framework 4.x csc.exe."
}

Write-Host "Building AirDesk.exe using $csc..."
$iconArgs = @()
if (Test-Path "assets\airdesk.ico") {
    $iconArgs += "/win32icon:assets\airdesk.ico"
}
if (Test-Path "assets\airdesk_icon.png") {
    $iconArgs += "/resource:assets\airdesk_icon.png,airdesk_icon.png"
}
& $csc /nologo /target:winexe /optimize+ /out:AirDesk.exe @iconArgs /r:System.Windows.Forms.dll /r:System.Drawing.dll src\gui\windows\AirDeskApp.cs
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
Write-Host "Built AirDesk.exe successfully."
