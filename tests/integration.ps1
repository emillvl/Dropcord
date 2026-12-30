param(
    [Parameter(Mandatory)][string]$Drop,
    [switch]$Resolvers,
    [switch]$Streams,
    [string]$FFprobe
)

$ErrorActionPreference = 'Stop'
$Drop = (Resolve-Path -LiteralPath $Drop).Path
$work = Join-Path (Split-Path -Parent $Drop) ('integration-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
$node = (Get-Command node.exe -ErrorAction Stop).Source
$fixtureOutput = Join-Path $work 'fixture.stdout'
$fixtureOptions = @{
    FilePath = $node
    ArgumentList = '"' + (Join-Path $PSScriptRoot 'fixture.mjs') + '"'
    RedirectStandardOutput = $fixtureOutput
    RedirectStandardError = Join-Path $work 'fixture.stderr'
    WindowStyle = 'Hidden'
    PassThru = $true
}
$fixture = Start-Process @fixtureOptions

function Assert-That($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

function Invoke-Drop([string[]]$Command, [int]$Expected = 0, [string]$InputUrl) {
    $start = [System.Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $Drop
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $start.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $start.RedirectStandardInput = $PSBoundParameters.ContainsKey('InputUrl')
    if ($start.RedirectStandardInput) {
        $start.StandardInputEncoding = [System.Text.UTF8Encoding]::new($false)
    }
    foreach ($argument in $Command) { $start.ArgumentList.Add($argument) }
    $process = [System.Diagnostics.Process]::Start($start)
    try {
        if ($start.RedirectStandardInput) {
            $process.StandardInput.WriteLine($InputUrl)
            $process.StandardInput.Close()
        }
        $result = $process.StandardOutput.ReadToEndAsync()
        $errors = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(25000)) {
            $process.Kill()
            throw 'Dropcord did not exit within the test timeout.'
        }
        Assert-That ($process.ExitCode -eq $Expected) ("Expected exit $Expected, got " +
            $process.ExitCode + ". " + $errors.GetAwaiter().GetResult() + $result.GetAwaiter().GetResult())
        return $result.GetAwaiter().GetResult()
    } finally {
        $process.Dispose()
    }
}

try {
    $port = $null
    for ($attempt = 0; $attempt -lt 100 -and -not $port; ++$attempt) {
        if (Test-Path -LiteralPath $fixtureOutput) { $port = Get-Content -LiteralPath $fixtureOutput -TotalCount 1 }
        if (-not $port) { Start-Sleep -Milliseconds 25 }
    }
    Assert-That ($port -match '^\d+$') 'The loopback HTTP fixture did not start.'
    $base = 'http://127.0.0.1:' + $port
    $save = Join-Path $work 'saved files'
    $env:DROPCORD_METADATA_TIMEOUT_MS = '2500'

    $usage = Invoke-Drop @()
    Assert-That ($usage -match 'drop <url>') 'Running without arguments did not print usage.'
    $null = Invoke-Drop @('--copy') 2
    $inputInfo = Invoke-Drop @('-', '--info') -InputUrl "$base/signed?media=a%2Fb%2Bc&v=1"
    Assert-That ($inputInfo -match 'Direct HTTP') 'Reading a URL from stdin changed its query string.'
    $null = Invoke-Drop @('-', '--info') 2 -InputUrl ''

    $info = Invoke-Drop @("$base/direct.png", '--info')
    Assert-That ($info -match 'image png') 'Direct metadata omitted the image type.'
    $stats = Invoke-RestMethod -Uri "$base/stats"
    Assert-That ($stats.requests.'/direct.png' -eq 1) 'Direct info made a request beyond HEAD.'
    foreach ($route in @('direct.png', 'direct.png', 'redirect', 'unknown', 'unknown-length.png',
                         'wrong-type', 'signed?media=a%2Fb%2Bc&v=1', 'odd-name.png', 'resume.bmp')) {
        $result = Invoke-Drop @("$base/$route", '--out', $save)
        Assert-That ($result -match '^Saved: ') "No successful save for $route."
    }
    Assert-That (Test-Path -LiteralPath (Join-Path $save 'direct (2).png')) 'Filename collision did not preserve both files.'
    $unicodeName = [string][char]0x00C7 + 'i' + [char]0x00E7 + 'ek.png'
    Assert-That (Test-Path -LiteralPath (Join-Path $save $unicodeName)) 'Encoded Unicode filename failed.'
    Assert-That ((Get-ChildItem -LiteralPath $save -File).Count -eq 9) 'A direct file escaped the output directory.'
    $signature = (Get-FileHash -LiteralPath (Join-Path $save 'direct.png')).Hash
    Assert-That ((Get-FileHash -LiteralPath (Join-Path $save 'unknown.png')).Hash -eq $signature) 'Original bytes changed.'
    $stats = Invoke-RestMethod -Uri "$base/stats"
    Assert-That ($stats.resumed -eq 1) 'Interrupted transfer did not resume with If-Range.'

    $failed = Join-Path $work 'failed'
    $null = Invoke-Drop @("$base/fake.png", '--out', $failed) 8
    $null = Invoke-Drop @("$base/broken.png", '--out', $failed) 8
    $null = Invoke-Drop @("$base/truncated.bmp", '--out', $failed) 6
    $null = Invoke-Drop @("$base/too-large.png", '--out', $failed) 7
    $null = Invoke-Drop @("$base/redirect-loop", '--out', $failed) 6
    $null = Invoke-Drop @("$base/redirect-local", '--out', $failed) 4
    $null = Invoke-Drop @("$base/forbidden", '--out', $failed) 4
    $null = Invoke-Drop @("$base/rate", '--out', $failed) 5
    $env:DROPCORD_METADATA_TIMEOUT_MS = '400'
    $null = Invoke-Drop @("$base/timeout", '--info') 6
    $env:DROPCORD_METADATA_TIMEOUT_MS = '2500'
    Assert-That (@(Get-ChildItem -LiteralPath $failed -Force).Count -eq 0) 'A failed transfer left files behind.'
    $partialName = '.dropcord-' + [guid]::NewGuid().ToString('N') + '.part'
    $partial = New-Item -ItemType File -Path (Join-Path $save $partialName)
    $partial.LastWriteTimeUtc = [datetime]::UtcNow.AddDays(-2)
    $null = Invoke-Drop @("$base/direct.png", '--out', $save)
    Assert-That (-not (Test-Path -LiteralPath $partial.FullName)) 'An expired staged file remained.'
    $parallel = Join-Path $work 'concurrent'
    $null = Invoke-Drop @("$base/concurrent/a.bmp", "$base/concurrent/b.bmp",
                         "$base/concurrent/c.bmp", "$base/concurrent/d.bmp", '--out', $parallel)
    $stats = Invoke-RestMethod -Uri "$base/stats"
    Assert-That ($stats.peakConcurrent -ge 2 -and $stats.peakConcurrent -le 3) 'Downloads did not stay within the worker limit.'
    Assert-That ($stats.requests.'/rate' -eq 1) 'Rate-limited response was retried.'
    Assert-That ($stats.requests.'/forbidden' -eq 1) 'Access denial was retried.'

    if ($Resolvers) {
        $generic = Join-Path $work 'generic'
        $null = Invoke-Drop @("$base/gallery", '--all', '--out', $generic)
        Assert-That ((Get-ChildItem -LiteralPath $generic -File).Count -eq 2) 'Gallery variants were not grouped.'
        Assert-That (Test-Path -LiteralPath (Join-Path $generic 'photo-large.png')) 'Responsive ranking missed the best image.'
        $null = Invoke-Drop @("$base/weblog/article", '--out', $generic)
        $result = Invoke-Drop @("$base/structured", '--info')
        Assert-That ($result -match '64x48' -and $result -match 'Dropcord fixtures') 'JSON-LD dimensions or attribution were lost.'
        $null = Invoke-Drop @("$base/play-only", '--out', $failed) 4
        $null = Invoke-Drop @("$base/disabled", '--out', $failed) 4
        $null = Invoke-Drop @("$base/large-page", '--info') 3
        $stats = Invoke-RestMethod -Uri "$base/stats"
        Assert-That (-not $stats.requests.'/logo.png') 'An incidental image was retrieved.'
    }

    if ($Streams) {
        $stream = Join-Path $work 'stream'
        $null = Invoke-Drop @("$base/stream/index.m3u8", '--out', $stream)
        $null = Invoke-Drop @("$base/stream/fmp4.m3u8", '--out', $stream)
        $null = Invoke-Drop @("$base/stream/static.mpd", '--out', $stream)
        $null = Invoke-Drop @("$base/stream/dual.mpd", '--out', $stream)
        $peer = Invoke-Drop @("$base/w/123456789abcdefghijklm", '--info')
        Assert-That ($peer -match 'PeerTube' -and $peer -match '160x90') 'PeerTube metadata was not resolved.'
        $null = Invoke-Drop @("$base/w/123456789abcdefghijklm", '--out', $stream)
        $null = Invoke-Drop @("$base/videos/watch/babbccdd-1460-4e40-97ef-5052328f4aa4", '--info') 4
        $null = Invoke-Drop @("$base/protected.m3u8", '--out', $failed) 4
        $null = Invoke-Drop @("$base/protected.mpd", '--out', $failed) 4
        $stats = Invoke-RestMethod -Uri "$base/stats"
        Assert-That ($stats.deniedKey -eq 0) 'A protected playlist triggered a key or segment request.'
        $streamFiles = @(Get-ChildItem -LiteralPath $stream -File)
        Assert-That ($streamFiles.Count -eq 5) 'Stream deliveries are missing.'
        if ($FFprobe) {
            foreach ($file in $streamFiles) {
                $details = (& $FFprobe -v error -show_entries 'stream=codec_name,codec_type,width,height' -of json $file.FullName) | ConvertFrom-Json
                $video = @($details.streams | Where-Object codec_type -eq 'video')
                $audio = @($details.streams | Where-Object codec_type -eq 'audio')
                Assert-That ($video.Count -eq 1 -and $video[0].codec_name -eq 'h264' -and
                    $video[0].width -eq 160 -and $video[0].height -eq 90) "Video format changed for $($file.Name)."
                if ($file.BaseName -eq 'dual') {
                    Assert-That ($audio.Count -eq 1 -and $audio[0].codec_name -eq 'aac') 'DASH remux lost the AAC track.'
                } else {
                    Assert-That ($audio.Count -eq 0) "An unexpected audio track appeared in $($file.Name)."
                }
            }
        }
    }
    'Dropcord HTTP integration tests passed.'
} finally {
    if (-not $fixture.HasExited) { Stop-Process -Id $fixture.Id }
    $fixture.Dispose()
}
