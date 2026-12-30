<#
  pdf-babeldoc.ps1  --  local, layout-preserving PDF translation

  Engine : BabelDOC 0.6.4 -- the same engine behind the document-translation
           product you compared against, so the bilingual layout style matches.
  Backend: DeepSeek API over the OpenAI-compatible protocol.

  Install the engine (already done on this machine):
      uv tool install --python 3.12 BabelDOC

  Usage
      .\pdf-babeldoc.ps1 "paper.pdf"
      .\pdf-babeldoc.ps1 "a.pdf" "b.pdf"
      .\pdf-babeldoc.ps1 "paper.pdf" -LangOut ja
      .\pdf-babeldoc.ps1 "paper.pdf" -OutDir D:\out -Alternating
      .\pdf-babeldoc.ps1 "paper.pdf" -FontFamily serif -Qps 8

  API key
      Set it once for your user account, then open a NEW terminal:
          setx DEEPSEEK_API_KEY "sk-xxxxxxxx"
      or pass -ApiKey "sk-xxxxxxxx" explicitly.

  Notes
      * First run downloads ~330 MB of layout/font assets into
        %USERPROFILE%\.cache\babeldoc (already present on this machine).
      * huggingface.co is unreachable here, so HF_ENDPOINT is pinned to
        the hf-mirror.com mirror automatically.
      * Terms are auto-extracted by default (extra API calls, better
        terminology consistency). Use -NoTermExtraction to skip.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0, ValueFromRemainingArguments = $true)]
    [string[]]$Files,

    [string]$LangIn   = 'en',
    [string]$LangOut  = 'zh',
    [string]$Model    = 'deepseek-chat',
    [string]$BaseUrl  = 'https://api.deepseek.com/v1',
    [string]$ApiKey   = $env:DEEPSEEK_API_KEY,
    [string]$OutDir   = '',
    [string]$Glossary = '',
    [int]$Qps         = 4,
    [string]$FontFamily = '',
    [switch]$Alternating,
    [switch]$WithWatermark,
    [switch]$MonoOnly,
    [switch]$DualOnly,
    [switch]$NoTermExtraction
)

$ErrorActionPreference = 'Stop'

# --- 1. engine present? -------------------------------------------------
$engine = Get-Command babeldoc -ErrorAction SilentlyContinue
if (-not $engine) {
    Write-Host '[!] babeldoc not found. Install it with:' -ForegroundColor Red
    Write-Host '    uv tool install --python 3.12 BabelDOC' -ForegroundColor Yellow
    exit 1
}

# --- 2. api key ---------------------------------------------------------
if (-not $ApiKey) {
    Write-Host '[!] No DeepSeek API key supplied.' -ForegroundColor Red
    Write-Host '    Get one at https://platform.deepseek.com then run:' -ForegroundColor Yellow
    Write-Host '        setx DEEPSEEK_API_KEY "sk-xxxxxxxx"' -ForegroundColor Yellow
    Write-Host '    ...and open a new terminal (or pass -ApiKey).' -ForegroundColor Yellow
    exit 2
}

# --- 3. inputs ----------------------------------------------------------
$resolved = @()
foreach ($f in $Files) {
    $p = $f
    if (-not [IO.Path]::IsPathRooted($p)) { $p = Join-Path (Get-Location) $p }
    if (-not (Test-Path -LiteralPath $p)) {
        Write-Host "[!] not found: $p" -ForegroundColor Red
        exit 3
    }
    $resolved += (Get-Item -LiteralPath $p).FullName
}

if (-not $OutDir) { $OutDir = Split-Path -Parent $resolved[0] }
if (-not (Test-Path -LiteralPath $OutDir)) {
    New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
}

# model assets must come from the mirror; huggingface.co times out here
if (-not $env:HF_ENDPOINT) { $env:HF_ENDPOINT = 'https://hf-mirror.com' }

# --- 4. assemble the engine command -------------------------------------
$argv = @()
foreach ($p in $resolved) { $argv += @('--files', $p) }

$argv += @(
    '--openai',
    '--openai-model',    $Model,
    '--openai-base-url', $BaseUrl,
    '--openai-api-key',  $ApiKey,
    '--lang-in',  $LangIn,
    '--lang-out', $LangOut,
    '--output',   $OutDir,
    '--qps',      "$Qps"
)

if ($WithWatermark) { $argv += @('--watermark-output-mode', 'watermarked') }
else                { $argv += @('--watermark-output-mode', 'no_watermark') }

if ($Alternating)      { $argv += '--use-alternating-pages-dual' }
if ($MonoOnly)         { $argv += '--no-dual' }
if ($DualOnly)         { $argv += '--no-mono' }
if ($NoTermExtraction) { $argv += '--no-auto-extract-glossary' }
if ($Glossary)         { $argv += @('--glossary-files', $Glossary) }
if ($FontFamily)       { $argv += @('--primary-font-family', $FontFamily) }

Write-Host ''
Write-Host "engine : $($engine.Source)"      -ForegroundColor Cyan
Write-Host "files  : $($resolved.Count)"     -ForegroundColor Cyan
Write-Host "lang   : $LangIn -> $LangOut    model: $Model" -ForegroundColor Cyan
Write-Host "output : $OutDir"                -ForegroundColor Cyan
Write-Host ''

# --- 5. run -------------------------------------------------------------
$started = Get-Date
& babeldoc @argv
$code = $LASTEXITCODE

Write-Host ''
if ($code -eq 0) {
    Write-Host '[OK] finished. New files in the output directory:' -ForegroundColor Green
    Get-ChildItem -LiteralPath $OutDir -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -ge $started.AddMinutes(-1) } |
        Sort-Object Name |
        ForEach-Object { Write-Host ("     {0}   ({1} KB)" -f $_.Name, [math]::Round($_.Length / 1KB, 1)) }
} else {
    Write-Host "[!] babeldoc exited with code $code" -ForegroundColor Red
}
exit $code
