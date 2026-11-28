# Build JARVIS from the source code.
#   powershell -ExecutionPolicy Bypass -File .\build.ps1
# Result: dist\Jarvis.exe, one file that you can copy to another PC.
# Add -Folder for a folder build instead, which starts faster.
# Close JARVIS first, or build somewhere else with  -Dist <folder>
param([string]$Dist = "dist", [switch]$Folder)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$agent = "vendor\node_modules\@agent-browser\cli-win32-x64-msvc\bin\agent-browser.exe"

function Assert-Ok($Step) { if ($LASTEXITCODE -ne 0) { throw "$Step failed" } }

if (-not (Test-Path $python)) {
    $versions = & py -0p | Out-String
    $pick = "3.13", "3.12", "3.11" | Where-Object { $versions -match [regex]::Escape($_) } |
        Select-Object -First 1
    if (-not $pick) { throw "Install Python 3.13 first: winget install -e --id Python.Python.3.13" }
    & py "-$pick" -m venv .venv
    Assert-Ok "Creating the virtual environment"
}

& $python -m pip install --disable-pip-version-check -r requirements.txt
Assert-Ok "Installing libraries"

if (-not (Test-Path $agent)) {
    # Vercel's agent-browser. --prefix keeps it inside this folder (needs vendor\package.json).
    if (-not (Test-Path "vendor\package.json")) { throw "vendor\package.json is missing" }
    & npm install --prefix vendor --no-audit --no-fund --ignore-scripts
    Assert-Ok "Installing agent-browser (needs Node.js)"
}

& $python -m unittest discover -s tests
Assert-Ok "Tests"

$layout = if ($Folder) { "--onedir" } else { "--onefile" }
& $python -m PyInstaller --noconfirm --clean --windowed $layout --name Jarvis --distpath $Dist `
    --icon assets\jarvis.ico --add-data "web;web" --add-binary "$agent;bin" `
    --collect-data piper --collect-data faster_whisper --collect-all ctranslate2 `
    --hidden-import piper.espeakbridge --exclude-module tkinter main.py
Assert-Ok "PyInstaller"

if ($Folder) {
    Copy-Item setup.ps1, README.md "$Dist\Jarvis\"
    Write-Host "`nBuilt: $Dist\Jarvis\Jarvis.exe (keep the whole Jarvis folder together)"
} else {
    Write-Host "`nBuilt: $Dist\Jarvis.exe (one file: copy it anywhere)"
}
