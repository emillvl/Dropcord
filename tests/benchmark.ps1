param(
    [Parameter(Mandatory)][string]$Drop,
    [Parameter(Mandatory)][string]$Probe,
    [Parameter(Mandatory)][string]$Base,
    [Parameter(Mandatory)][string]$Destination
)

$ErrorActionPreference = 'Stop'
$Drop = (Resolve-Path -LiteralPath $Drop).Path
$Probe = (Resolve-Path -LiteralPath $Probe).Path
$Destination = (New-Item -ItemType Directory -Force -Path $Destination).FullName

function Measure-Drop([string[]]$Command) {
    $start = [System.Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $Drop
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    foreach ($argument in $Command) { $start.ArgumentList.Add($argument) }
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    $run = [System.Diagnostics.Process]::Start($start)
    try {
        $null = $run.SafeHandle
        $stdout = $run.StandardOutput.ReadToEndAsync()
        $stderr = $run.StandardError.ReadToEndAsync()
        $maxMemory = 0
        while (-not $run.WaitForExit(2)) {
            $run.Refresh()
            try { $maxMemory = [math]::Max($maxMemory, $run.PeakWorkingSet64) } catch {}
            if ($clock.Elapsed.TotalSeconds -gt 30) {
                $run.Kill()
                throw 'Benchmark process exceeded 30 seconds.'
            }
        }
        $clock.Stop()
        if ($run.ExitCode -ne 0) { throw $stderr.GetAwaiter().GetResult() }
        $cpu = $null
        try { $maxMemory = [math]::Max($maxMemory, $run.PeakWorkingSet64) } catch {}
        try { $cpu = $run.TotalProcessorTime.TotalMilliseconds } catch {}
        $bytes = 0
        foreach ($line in $stdout.GetAwaiter().GetResult().Split([char]10)) {
            if ($line -match '^(?:\[\d+\] )?Saved: (.+)$') {
                $bytes += (Get-Item -LiteralPath $Matches[1].TrimEnd()).Length
            }
        }
        $speed = if ($bytes) { [math]::Round(($bytes / 1MB) / $clock.Elapsed.TotalSeconds, 2) } else { $null }
        return [ordered]@{
            wallMs = [math]::Round($clock.Elapsed.TotalMilliseconds, 1)
            cpuMs = $cpu
            peakMiB = if ($maxMemory) { [math]::Round($maxMemory / 1MB, 2) } else { $null }
            deliveredBytes = $bytes
            MiBPerSecond = $speed
        }
    } finally {
        $run.Dispose()
    }
}

$startup = @(1..9 | ForEach-Object { (Measure-Drop @('--version')).wallMs } | Sort-Object)
$resolve = @(1..7 | ForEach-Object { (Measure-Drop @("$Base/direct.png", '--info')).wallMs } | Sort-Object)
$first = @(1..7 | ForEach-Object { [double](& $Probe --first-byte "$Base/medium.bmp") } | Sort-Object)
$samples = [ordered]@{
    startupMedianMs = $startup[4]
    directInfoMedianMs = $resolve[3]
    firstBodyCallbackMedianMs = $first[3]
    small = Measure-Drop @("$Base/direct.png", '--out', $Destination)
    medium = Measure-Drop @("$Base/medium.bmp", '--out', $Destination)
    large = Measure-Drop @("$Base/large.bmp", '--out', $Destination)
    concurrent = Measure-Drop @("$Base/medium.bmp", "$Base/medium.bmp", "$Base/medium.bmp", '--out', $Destination)
}
$samples | ConvertTo-Json -Depth 4
