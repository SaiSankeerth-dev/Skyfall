$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Assets = Join-Path $Root "assets"
$IcoPath = Join-Path $Assets "skyfall.ico"
$LauncherPyw = Join-Path $PSScriptRoot "skyfall_app.pyw"

New-Item -ItemType Directory -Force -Path $Assets | Out-Null

# Locate signed pythonw.exe (prefer .venv, fallback PATH / LocalAppData Python).
$Pyw = Join-Path $Root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Pyw)) {
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Pyw = $cmd.Source }
}
if (-not (Test-Path $Pyw)) {
    throw "pythonw.exe not found. Run install.ps1 first."
}

# Generate studio-grade supersampled Windows .ico + PNG preview
$env:SKYFALL_ICO_OUT = $IcoPath
$env:SKYFALL_PNG_OUT = (Join-Path $Assets "skyfall.png")
$env:PYTHONPATH = "$Root;$Root\.deps"
python (Join-Path $PSScriptRoot "generate_icon.py")
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $IcoPath)) {
    throw "Failed to generate icon at $IcoPath"
}

# Create Desktop + Start Menu shortcuts running signed pythonw.exe (Device Guard safe!).
$wsh = New-Object -ComObject WScript.Shell
$targets = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Skyfall.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Skyfall.lnk")
)
foreach ($lnkPath in $targets) {
    $sc = $wsh.CreateShortcut($lnkPath)
    $sc.TargetPath = $Pyw
    $sc.Arguments = "`"$LauncherPyw`""
    $sc.WorkingDirectory = $Root
    $sc.IconLocation = "$IcoPath,0"
    $sc.Description = "Open or stop Skyfall desktop AI assistant"
    $sc.Save()
    Write-Host "SHORTCUT_SAVED: $lnkPath -> $Pyw `"$LauncherPyw`""
}
