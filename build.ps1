[CmdletBinding()]
param(
    [string]$Python = "",
    [switch]$SkipInstaller,
    [switch]$SkipTest,
    [switch]$SignUpdate,
    [string]$Iscc = ""
)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
Set-Location -LiteralPath $PSScriptRoot

function Assert-ToolExit {
    param([string]$Step)
    if ($LASTEXITCODE -ne 0) { throw "$Step failed with code $LASTEXITCODE" }
}
if (-not $Python) {
    $Python = Join-Path $PSScriptRoot ".venv-build\Scripts\python.exe"
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        if (-not (Test-Path -LiteralPath $Python)) {
            uv venv --python 3.12.13 .venv-build
            Assert-ToolExit 'uv venv'
        }
        uv pip install --python $Python --requirement requirements-lock.txt
        Assert-ToolExit 'dependency install'
    }
    else {
        if (-not (Test-Path -LiteralPath $Python)) {
            py -3.12 -m venv .venv-build
            Assert-ToolExit 'venv'
        }
        & $Python -m pip install --requirement requirements-lock.txt
        Assert-ToolExit 'dependency install'
    }
}
$Version = (& $Python -X utf8 -c "from studio import VERSION; print(VERSION)")
Assert-ToolExit 'version'
if (-not $SkipTest) {
    & $Python -X utf8 -m pytest -q
    Assert-ToolExit 'tests'
}
& $Python -X utf8 tools/build_icon.py
Assert-ToolExit 'icon'
& $Python -X utf8 tools/notices.py
Assert-ToolExit 'third party notices'
& $Python -X utf8 -m PyInstaller --noconfirm packaging/studio.spec
Assert-ToolExit 'PyInstaller'
if ($SignUpdate) {
    & $Python -X utf8 tools/sign_release.py --version $Version --tree --folder dist/PDFTranslationStudio
    Assert-ToolExit 'program signature'
}
$release = Join-Path $PSScriptRoot 'release'
New-Item -Path $release -ItemType Directory -Force | Out-Null
$name = "PDFTranslationStudio-$Version-win-x64"
$portable = Join-Path $release "$name-portable.zip"
$artifacts = @($portable)
& $Python -X utf8 tools/portable.py $portable
Assert-ToolExit 'portable archive'
if (-not $SkipInstaller) {
    if (-not $Iscc) {
        $Iscc = Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'
        if (-not (Test-Path -LiteralPath $Iscc)) {
            $Iscc = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
        }
    }
    & $Iscc '/Q' 'packaging\installer.iss'
    Assert-ToolExit 'installer'
    $artifacts += Join-Path $release "$name-setup.exe"
    if ($SignUpdate) {
        & $Python -X utf8 tools/sign_release.py --version $Version --folder $release
        Assert-ToolExit 'update manifest'
        $artifacts += Join-Path $release "update-$Version.json"
    }
}
$checks = foreach ($file in $artifacts) {
    $sha = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
    "$sha  $(Split-Path -Leaf $file)"
}
[IO.File]::WriteAllLines((Join-Path $release 'SHA256SUMS.txt'), [string[]]$checks, [Text.Encoding]::ASCII)
$checks
