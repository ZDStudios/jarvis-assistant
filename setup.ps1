# One time setup: downloads the speech models and the local AI model.
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
# Using Groq instead of a local AI model? Add  -SkipModel
param(
    [string]$Model = "qwen3:8b",
    [ValidateSet("tiny.en", "base.en", "small.en")][string]$Whisper = "base.en",
    [string]$Voice = "en_GB-alan-medium",
    [switch]$SkipModel
)
$ErrorActionPreference = "Stop"

$root = $env:JARVIS_HOME
if (-not $root) { $root = Join-Path $env:APPDATA "Jarvis" }
$whisperDir = Join-Path $root "models\whisper-$Whisper"
$voiceDir = Join-Path $root "voices"
New-Item -ItemType Directory -Force $whisperDir, $voiceDir | Out-Null

# A terminal running inside some Microsoft Store apps saves AppData files to a private
# folder that JARVIS cannot see. Stop before downloading anything there.
if (-not $env:JARVIS_HOME) {
    $marker = "setup-check-$PID.tmp"
    Set-Content -Path (Join-Path $root $marker) -Value "check"
    $hidden = Get-Item (Join-Path $env:LOCALAPPDATA "Packages\*\LocalCache\Roaming\Jarvis\$marker") `
        -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $root $marker)
    if ($hidden) {
        Write-Warning ("This terminal belongs to another app, so JARVIS would not see the " +
                       "downloads. Open Windows PowerShell from the Start menu and run this there.")
        exit 1
    }
}

function Save-Url($Url, $Path) {
    if ((Test-Path $Path) -and (Get-Item $Path).Length -gt 0) {
        Write-Host "  already have $(Split-Path $Path -Leaf)"
        return
    }
    Write-Host "  downloading $(Split-Path $Path -Leaf)"
    & curl.exe -L --fail --retry 3 --progress-bar -o "$Path.part" $Url
    if ($LASTEXITCODE -ne 0) { throw "Download failed: $Url" }
    Move-Item -Force "$Path.part" $Path
}

Write-Host "`n[1/3] Speech to text: Whisper $Whisper"
$base = "https://huggingface.co/Systran/faster-whisper-$Whisper/resolve/main"
foreach ($file in "config.json", "tokenizer.json", "vocabulary.txt", "model.bin") {
    Save-Url "$base/$file" (Join-Path $whisperDir $file)
}

Write-Host "`n[2/3] Local voice: Piper $Voice"
if ($Voice -notmatch '^(([a-z]+)_[A-Z]+)-(.+)-(x_low|low|medium|high)$') {
    throw "Voice names look like en_GB-alan-medium"
}
$url = "https://huggingface.co/rhasspy/piper-voices/resolve/main/" +
       "$($Matches[2])/$($Matches[1])/$($Matches[3])/$($Matches[4])/$Voice"
Save-Url "$url.onnx" (Join-Path $voiceDir "$Voice.onnx")
Save-Url "$url.onnx.json" (Join-Path $voiceDir "$Voice.onnx.json")

Write-Host "`n[3/3] AI model: $Model"
if ($SkipModel) {
    Write-Host "  skipped"
} else {
    $ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $ollama) {
        $candidate = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path $candidate) { $ollama = $candidate }
    }
    if (-not $ollama) {
        Write-Warning "Ollama is not installed. Install it with:"
        Write-Host "    winget install -e --id Ollama.Ollama"
        Write-Host "  (or from https://ollama.com/download), then run this script again."
        Write-Host "  Or skip Ollama: open JARVIS > Settings and choose Groq."
        exit 1
    }
    & $ollama pull $Model
    if ($LASTEXITCODE -ne 0) { throw "ollama pull failed. Is the Ollama app running?" }
}

Write-Host "`nSetup finished. Files are in $root"
if ($Model -ne "qwen3:8b" -or $Whisper -ne "base.en" -or $Voice -ne "en_GB-alan-medium") {
    Write-Host "You picked non-default models: select the same names in JARVIS > Settings."
}
