param(
    [Parameter(Mandatory)][string]$FFmpeg,
    [Parameter(Mandatory)][string]$Destination
)

$ErrorActionPreference = 'Stop'
$FFmpeg = (Resolve-Path -LiteralPath $FFmpeg).Path
$Destination = (New-Item -ItemType Directory -Force -Path $Destination).FullName

function Encode([string[]]$Command) {
    Push-Location -LiteralPath $Destination
    try {
        & $FFmpeg -hide_banner -loglevel error -nostdin -y @Command
        if ($LASTEXITCODE -ne 0) { throw "FFmpeg fixture generation failed with exit $LASTEXITCODE." }
    } finally {
        Pop-Location
    }
}

$video = Join-Path $Destination 'silent.mp4'
Encode @('-f', 'lavfi', '-i', 'anullsrc=channel_layout=mono:sample_rate=48000',
         '-t', '1', '-c:a', 'pcm_s16le', (Join-Path $Destination 'silence.wav'))
Encode @('-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=24', '-t', '3', '-an', '-c:v', 'libx264',
         '-pix_fmt', 'yuv420p', '-g', '24', '-keyint_min', '24', '-sc_threshold', '0',
         '-movflags', '+faststart', $video)
Encode @('-i', $video, '-c', 'copy', '-f', 'hls', '-hls_time', '1', '-hls_playlist_type', 'vod',
         '-hls_segment_filename', (Join-Path $Destination 'seg%02d.ts'), (Join-Path $Destination 'index.m3u8'))
Encode @('-i', $video, '-c', 'copy', '-f', 'hls', '-hls_time', '1', '-hls_playlist_type', 'vod',
         '-hls_segment_type', 'fmp4', '-hls_fmp4_init_filename', 'init.mp4',
         '-hls_segment_filename', (Join-Path $Destination 'p%02d.m4s'), (Join-Path $Destination 'fmp4.m3u8'))
Encode @('-i', $video, '-c', 'copy', '-f', 'dash', '-seg_duration', '1', '-use_template', '1',
         '-use_timeline', '1', '-init_seg_name', 'init-$RepresentationID$.m4s',
         '-media_seg_name', 'chunk-$RepresentationID$-$Number%05d$.m4s',
         (Join-Path $Destination 'static.mpd'))
Encode @('-i', $video, '-f', 'lavfi', '-i', 'anullsrc=channel_layout=mono:sample_rate=48000',
         '-t', '3', '-c:v', 'copy', '-c:a', 'aac', '-f', 'dash', '-seg_duration', '1',
         '-use_template', '1', '-use_timeline', '1', '-init_seg_name', 'dual-init-$RepresentationID$.m4s',
         '-media_seg_name', 'dual-$RepresentationID$-$Number%05d$.m4s', (Join-Path $Destination 'dual.mpd'))
Write-Output $Destination
