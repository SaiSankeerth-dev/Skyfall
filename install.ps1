<#
.SYNOPSIS
  One-command portable Windows installer for Skyfall Desktop Agent.
.DESCRIPTION
  Run locally:   powershell -ExecutionPolicy Bypass -File .\install.ps1
  Run remotely:  irm https://raw.githubusercontent.com/SaiSankeerth-dev/Skyfall/main/install.ps1 | iex
#>
param(
    [string]$InstallDir = "$env:USERPROFILE\Skyfall",
    [string]$RepoUrl = "https://github.com/SaiSankeerth-dev/Skyfall.git",
    [switch]$EnableStartup,
    [switch]$NoPrompt,
    [switch]$CheckOnly,
    [switch]$WithPdf
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

function Find-Python {
    foreach ($cand in @(
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"
    )) {
        if (Test-Path $cand) { return $cand }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

Write-Host "Skyfall Windows Installer" -ForegroundColor White

# 1. Resolve target directory (use script folder when run inside an existing Skyfall repo)
$ScriptRoot = if ($PSScriptRoot) { $PSScriptRoot } else { "" }
if ($ScriptRoot -and (Test-Path (Join-Path $ScriptRoot "skyfall\main.py"))) {
    $Target = $ScriptRoot
} else {
    $Target = $InstallDir
    if (-not (Test-Path (Join-Path $Target "skyfall\main.py"))) {
        if (-not $RepoUrl) {
            Write-Host "ERROR: No local Skyfall folder found and -RepoUrl was not provided." -ForegroundColor Red
            Write-Host "Host this folder on GitHub and set -RepoUrl, or run install.ps1 from inside the Skyfall folder."
            exit 1
        }
        Write-Step "Cloning Skyfall into $Target"
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
            winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements
        }
        git clone --depth 1 $RepoUrl $Target
    }
}

Write-Step "Checking Python 3.11+"
$Py = Find-Python
if (-not $Py) {
    if ($CheckOnly) { Write-Host "MISSING: Python 3.11+" -ForegroundColor Yellow; exit 1 }
    Write-Host "Python not found — installing Python 3.13 via winget..."
    winget install -e --id Python.Python.3.13 --accept-package-agreements --accept-source-agreements
    $Py = Find-Python
    if (-not $Py) { throw "Python installed, but not yet visible in PATH. Open a new terminal and re-run install.ps1." }
}
$PyVer = & $Py -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"
Write-Host "Using Python $PyVer at $Py"

if ($CheckOnly) {
    Write-Host "CHECK_ONLY_OK target=$Target python=$PyVer" -ForegroundColor Green
    exit 0
}

# 2. Install dependencies into local .deps (WDAC-safe: avoids unsigned .venv\Scripts\python.exe shims)
$Deps = Join-Path $Target ".deps"
$Req = Join-Path $Target "requirements.txt"
Write-Step "Installing dependencies into .deps"
New-Item -ItemType Directory -Force -Path $Deps | Out-Null
& $Py -m pip install --upgrade --target $Deps -r $Req
Write-Step "Installing dxcam (DXGI hardware screen capture, --no-deps)"
& $Py -m pip install --upgrade --no-deps --target $Deps dxcam==0.3.0
if ($WithPdf) {
    Write-Step "Installing optional PDF reader (pypdf)"
    & $Py -m pip install --upgrade --target $Deps pypdf
}

# 3. Create .env from template if missing (never overwrites existing keys)
$EnvFile = Join-Path $Target ".env"
$EnvTpl = Join-Path $Target ".env.example"
if (-not (Test-Path $EnvFile) -and (Test-Path $EnvTpl)) {
    Copy-Item $EnvTpl $EnvFile
    if (-not $NoPrompt) {
        $sec = Read-Host "Optional: enter your GEMINI_API_KEY (press Enter to add later in Skyfall -> Backends)" -AsSecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
        try {
            $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
        } finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
        if ($plain -and $plain.Trim()) {
            $trimmed = $plain.Trim()
            if ($trimmed -match "[\r\n]") { throw "API key cannot contain newlines." }
            $lines = Get-Content $EnvFile | ForEach-Object {
                if ($_ -match "^GEMINI_API_KEY=") { "GEMINI_API_KEY=$trimmed" } else { $_ }
            }
            Set-Content -Path $EnvFile -Value $lines -Encoding UTF8
            Write-Host "Saved GEMINI_API_KEY locally in .env" -ForegroundColor Green
        }
    }
}

# 4. Create Desktop shortcut
Write-Step "Creating Desktop shortcut"
$Wsh = New-Object -ComObject WScript.Shell
$Desktop = [Environment]::GetFolderPath("Desktop")
$Pyw = Join-Path (Split-Path $Py -Parent) "pythonw.exe"
if (-not (Test-Path $Pyw)) { $Pyw = $Py }
$Shortcut = $Wsh.CreateShortcut((Join-Path $Desktop "Skyfall.lnk"))
$Shortcut.TargetPath = $Pyw
$Shortcut.Arguments = "`"$(Join-Path $Target 'skyfall\main.py')`" --panel --wake"
$Shortcut.WorkingDirectory = $Target
$Shortcut.Description = "Skyfall Desktop Assistant"
$Shortcut.Save()

# 5. Optional hidden wake-word startup entry
if ($EnableStartup) {
    Write-Step "Enabling hidden wake-word startup"
    $env:SKYFALL_DEPS = $Deps
    $env:SKYFALL_TARGET = $Target
    & $Py -c "import os, sys; sys.path[:0]=[os.environ['SKYFALL_DEPS'], os.environ['SKYFALL_TARGET']]; from skyfall.startup import enable_autostart; print(enable_autostart(wake=True, hidden=True))"
}

# 6. Quick compile, hardware-based model recommendation & self-check
Write-Step "Verifying installation & recommending best model for this laptop"
& $Py -m compileall -q (Join-Path $Target "skyfall")
$env:SKYFALL_DEPS = $Deps
$env:SKYFALL_TARGET = $Target
$AdvisorScript = @"
import os, sys
sys.path[:0] = [os.environ['SKYFALL_DEPS'], os.environ['SKYFALL_TARGET']]
from skyfall.hardware_advisor import recommend_models
r = recommend_models()
hw = r['hardware']
print('Laptop:', hw['ram_gb'], 'GB RAM |', hw['cpu_threads'], 'threads |', hw['gpu'])
print('Best Cloud Voice Model:', r['recommended_live_model'])
print('Best Offline Ollama Model:', r['recommended_ollama_model'])
print('Capture Profile:', r['capture_profile'])
print('Reason:', r['reason'])
if r['ollama_pull_cmd']:
    print('Optional offline pull:', r['ollama_pull_cmd'])
"@
$AdvisorScript | & $Py -
Write-Host "`nSkyfall is installed!" -ForegroundColor Green
Write-Host "1. Double-click 'Skyfall' on your Desktop (or run Start-Skyfall.cmd)."
Write-Host "2. Open ... -> Guide to add your GEMINI_API_KEY, Enroll Voice, and Calibrate Mic."
Write-Host "3. Optional: load $(Join-Path $Target 'extension') in chrome://extensions -> Load unpacked."
Write-Host "Safety: press Esc twice anytime to stop and revoke all control."
