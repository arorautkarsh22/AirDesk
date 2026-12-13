$ErrorActionPreference = "Stop"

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
if (Test-Path "airdesk.ico") {
    $iconArgs += "/win32icon:airdesk.ico"
}
if (Test-Path "airdesk_icon.png") {
    $iconArgs += "/resource:airdesk_icon.png"
}
& $csc /nologo /target:winexe /optimize+ /out:AirDesk.exe @iconArgs /r:System.Windows.Forms.dll /r:System.Drawing.dll AirDeskApp.cs
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
Write-Host "Built AirDesk.exe successfully."
