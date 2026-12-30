$executables = @(
    (Join-Path $PSScriptRoot 'drop.exe')
    (Join-Path $PSScriptRoot 'out\windows-x64\Release\drop.exe')
    if ($env:LOCALAPPDATA) {
        Join-Path $env:LOCALAPPDATA 'Programs\Dropcord\0.1.0\drop.exe'
    }
)

foreach ($executable in $executables) {
    if (Test-Path -LiteralPath $executable -PathType Leaf) {
        & $executable @args
        exit $LASTEXITCODE
    }
}

[Console]::Error.WriteLine('Dropcord executable not found. See README.md for installation and build instructions.')
exit 9009
