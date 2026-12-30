param(
    [string]$BuildDirectory = 'out/windows-x64',
    [string]$Distribution = 'dist',
    [string]$CMake = 'cmake.exe'
)

$ErrorActionPreference = 'Stop'
$build = (Resolve-Path -LiteralPath $BuildDirectory).Path
$drop = Join-Path $build 'Release/drop.exe'
$versionText = (& $drop --version)
$release = [regex]::Match([string]$versionText, '^Dropcord (\d+\.\d+\.\d+)$')
if ($LASTEXITCODE -ne 0 -or -not $release.Success) {
    throw 'Could not determine the version of the Release build.'
}
$name = 'Dropcord-' + $release.Groups[1].Value + '-windows-x64'
$destination = (New-Item -ItemType Directory -Force -Path $Distribution).FullName
$stage = Join-Path $build ('release-stage-' + [guid]::NewGuid().ToString('N'))
$archiveName = "$name.zip"
$archive = Join-Path $destination $archiveName
$pending = Join-Path $destination ($archiveName + '.' + [guid]::NewGuid().ToString('N') + '.tmp')

try {
    & $CMake --install $build --config Release --prefix $stage
    if ($LASTEXITCODE -ne 0) { throw 'CMake could not stage the package files.' }

    $output = [IO.File]::Open($pending, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try {
        $zip = [IO.Compression.ZipArchive]::new($output, [IO.Compression.ZipArchiveMode]::Create, $true)
        try {
            $files = Get-ChildItem -LiteralPath $stage -File -Recurse | Sort-Object FullName
            foreach ($file in $files) {
                $relative = [IO.Path]::GetRelativePath($stage, $file.FullName).Replace('\', '/')
                $entry = $zip.CreateEntry("$name/$relative", [IO.Compression.CompressionLevel]::Optimal)
                $entry.LastWriteTime = [DateTimeOffset]::new(2000, 1, 1, 0, 0, 0, [TimeSpan]::Zero)
                $stream = $entry.Open()
                try {
                    $inputFile = $file.OpenRead()
                    try { $inputFile.CopyTo($stream) } finally { $inputFile.Dispose() }
                } finally {
                    $stream.Dispose()
                }
            }
        } finally {
            $zip.Dispose()
        }
    } finally {
        $output.Dispose()
    }
    [IO.File]::Move($pending, $archive, $true)
    $hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $archiveName" | Set-Content -LiteralPath "$archive.sha256" -Encoding ascii
    Write-Output $archive
} finally {
    if (Test-Path -LiteralPath $pending -PathType Leaf) { Remove-Item -LiteralPath $pending }
    if (Test-Path -LiteralPath $stage -PathType Container) {
        $resolved = (Resolve-Path -LiteralPath $stage).Path
        $prefix = $build.TrimEnd('\') + '\'
        if ($resolved.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -and
            (Split-Path -Leaf $resolved).StartsWith('release-stage-')) {
            Remove-Item -LiteralPath $resolved -Force -Recurse
        }
    }
}
