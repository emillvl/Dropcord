[CmdletBinding()]
param([switch]$Offline, [switch]$FreezeOnly)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$packaging = Join-Path $repo 'packaging'
$inputs = Join-Path $repo '.build/inputs'
$runRoot = Join-Path $repo ('.build/runs/freeze-' + [guid]::NewGuid().ToString('N'))
$bootstrap = Get-Content -Raw -LiteralPath (Join-Path $packaging 'build-inputs.json') | ConvertFrom-Json
if (-not $IsWindows -or [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'This build requires PowerShell 7 on Windows x64.'
}

function Invoke-Checked([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Executable exited with code $LASTEXITCODE." }
}

function Get-PinnedArchive([object]$Item, [string]$Folder) {
    $archive = Join-Path $inputs $Item.file
    if (-not (Test-Path -LiteralPath $archive -PathType Leaf)) {
        if ($Offline) { throw "Missing pinned input $($Item.file)." }
        $pending = Join-Path $inputs ([guid]::NewGuid().ToString('N') + '.download')
        try {
            Invoke-Checked 'curl.exe' @('--fail', '--location', '--silent', '--show-error', '--retry', '2', '--max-time', '300', '--output', $pending, $Item.url)
            if ((Get-FileHash -LiteralPath $pending -Algorithm SHA256).Hash -ne $Item.sha256) {
                throw "Checksum mismatch for $($Item.file)."
            }
            [IO.File]::Move($pending, $archive)
        } finally {
            if (Test-Path -LiteralPath $pending -PathType Leaf) { Remove-Item -LiteralPath $pending }
        }
    }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Item.sha256) {
        throw "Checksum mismatch for $($Item.file)."
    }
    $target = Join-Path $inputs $Folder
    if (-not (Test-Path -LiteralPath $target -PathType Container)) {
        $staging = Join-Path $inputs ([guid]::NewGuid().ToString('N') + '.extract')
        [IO.Compression.ZipFile]::ExtractToDirectory($archive, $staging)
        [IO.Directory]::Move($staging, $target)
    }
}

Push-Location -LiteralPath $repo
try {
    New-Item -ItemType Directory -Force -Path $inputs, $runRoot | Out-Null
    Get-PinnedArchive $bootstrap.python 'cpython'
    Get-PinnedArchive $bootstrap.ffmpeg 'ffmpeg'
    Get-PinnedArchive $bootstrap.chromium 'chromium'
    $base = Join-Path $inputs 'cpython/tools/python.exe'
    $environment = Join-Path $repo '.venv'
    $python = Join-Path $environment 'Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        Invoke-Checked $base @('-m', 'venv', $environment)
    }
    Invoke-Checked $python @('-c', "import struct, sys; assert struct.calcsize('P') == 8 and sys.version_info[:3] == (3, 13, 17), sys.version")
    $wheelhouse = Join-Path $repo '.build/wheels'
    New-Item -ItemType Directory -Force -Path $wheelhouse | Out-Null
    $locks = @('-r', (Join-Path $packaging 'requirements-runtime.lock'), '-r', (Join-Path $packaging 'requirements-build.lock'))
    if (-not $Offline) {
        Invoke-Checked $python (@('-m', 'pip', '--isolated', '--disable-pip-version-check', 'download', '--only-binary=:all:', '--require-hashes', '--dest', $wheelhouse) + $locks)
    }
    Invoke-Checked $python (@('-m', 'pip', '--isolated', '--disable-pip-version-check', 'install', '--no-index', '--find-links', $wheelhouse, '--require-hashes') + $locks)
    Invoke-Checked $python @('-m', 'pip', 'check')
    $env:PYTHONHASHSEED = '0'
    $env:SOURCE_DATE_EPOCH = '1798588800'
    $env:PYINSTALLER_CONFIG_DIR = (Join-Path $runRoot 'pyinstaller-cache')
    Invoke-Checked $python @('-m', 'PyInstaller', '--noconfirm', '--clean', '--log-level', 'WARN', '--workpath', (Join-Path $runRoot 'work'), '--distpath', (Join-Path $runRoot 'dist'), (Join-Path $packaging 'Dropcord.spec'))
    $frozen = Join-Path $runRoot 'dist/drop'
    if ($FreezeOnly) {
        Write-Output $frozen
    } else {
        Invoke-Checked $python @('scripts/release.py', $frozen, (Join-Path $repo 'dist'))
    }
} finally {
    Pop-Location
}
