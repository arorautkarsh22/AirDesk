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

Write-Host "Building AutoScroller.exe using $csc..."
& $csc /nologo /target:winexe /optimize+ /out:AutoScroller.exe /r:System.Windows.Forms.dll /r:System.Drawing.dll AutoScrollerApp.cs
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
Write-Host "Built AutoScroller.exe successfully."
