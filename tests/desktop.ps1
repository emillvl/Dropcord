param(
    [Parameter(Mandatory)][string]$Drop,
    [Parameter(Mandatory)][string]$Base,
    [switch]$LeaveImage
)

$ErrorActionPreference = 'Stop'
$Drop = (Resolve-Path -LiteralPath $Drop).Path
if ([System.Threading.Thread]::CurrentThread.GetApartmentState() -ne 'STA') {
    throw 'Run the desktop acceptance test from pwsh -STA.'
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Threading;

public static class DropcordClipboardCheck {
    [DllImport("user32.dll")]
    public static extern bool OpenClipboard(IntPtr owner);
    [DllImport("user32.dll")]
    public static extern bool CloseClipboard();
    [DllImport("user32.dll")]
    public static extern IntPtr GetClipboardData(uint format);
    [DllImport("user32.dll")]
    public static extern uint GetClipboardSequenceNumber();
    [DllImport("kernel32.dll")]
    public static extern IntPtr GlobalLock(IntPtr memory);
    [DllImport("kernel32.dll")]
    public static extern bool GlobalUnlock(IntPtr memory);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr CreateWindowEx(uint exStyle, string windowClass, string name,
        uint style, int x, int y, int width, int height, IntPtr parent, IntPtr menu,
        IntPtr instance, IntPtr parameter);
    [DllImport("user32.dll")]
    private static extern bool DestroyWindow(IntPtr window);

    public static IDisposable HoldClipboard() { return new ClipboardLease(); }

    private sealed class ClipboardLease : IDisposable {
        private readonly ManualResetEventSlim ready = new ManualResetEventSlim(false);
        private readonly ManualResetEventSlim released = new ManualResetEventSlim(false);
        private readonly Thread holder;
        private bool locked;

        internal ClipboardLease() {
            holder = new Thread(Work);
            holder.IsBackground = true;
            holder.SetApartmentState(ApartmentState.STA);
            holder.Start();
            if (!ready.Wait(TimeSpan.FromSeconds(2)) || !locked) {
                released.Set();
                throw new InvalidOperationException("Could not hold the Windows clipboard for the test.");
            }
        }

        private void Work() {
            var window = CreateWindowEx(0, "STATIC", "Dropcord test", 0, 0, 0, 0, 0,
                new IntPtr(-3), IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
            locked = window != IntPtr.Zero && OpenClipboard(window);
            ready.Set();
            if (locked) {
                released.Wait(TimeSpan.FromSeconds(10));
                CloseClipboard();
            }
            if (window != IntPtr.Zero) DestroyWindow(window);
        }

        public void Dispose() {
            released.Set();
            holder.Join();
            released.Dispose();
            ready.Dispose();
        }
    }

    public static bool CheckImage() {
        if (!OpenClipboard(IntPtr.Zero)) return false;
        try {
            var image = GetClipboardData(17);
            if (image == IntPtr.Zero) return false;
            var pixels = GlobalLock(image);
            if (pixels == IntPtr.Zero) return false;
            try {
                return Marshal.ReadInt32(pixels, 0) == 124 &&
                    Marshal.ReadInt32(pixels, 4) == 64 &&
                    Marshal.ReadInt32(pixels, 8) == -48 &&
                    Marshal.ReadInt32(pixels, 52) == unchecked((int)0xff000000) &&
                    Marshal.ReadByte(pixels, 127) == 96;
            } finally {
                GlobalUnlock(image);
            }
        } finally {
            CloseClipboard();
        }
    }
}
'@

function Require($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

function Invoke-Acceptance([string[]]$Command, [int]$Expected = 0) {
    $start = [System.Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $Drop
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    foreach ($argument in $Command) { $start.ArgumentList.Add($argument) }
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    $process = [System.Diagnostics.Process]::Start($start)
    try {
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(20000)) {
            $process.Kill()
            throw 'Dropcord exceeded the desktop test timeout.'
        }
        $timer.Stop()
        Require ($process.ExitCode -eq $Expected) ("Expected $Expected but received " +
            $process.ExitCode + ' ' + $stderr.GetAwaiter().GetResult())
        return @{ Body = $stdout.GetAwaiter().GetResult(); Milliseconds = $timer.Elapsed.TotalMilliseconds }
    } finally {
        $process.Dispose()
    }
}

$initial = [System.Windows.Forms.Clipboard]::GetDataObject()
$verifiedFile = $null
try {
    $pictures = Join-Path ([Environment]::GetFolderPath('MyPictures')) 'Dropcord'
    $result = Invoke-Acceptance @("$Base/direct.png")
    $verifiedFile = $result.Body.Trim() -replace '^Saved: ', ''
    Require ((Split-Path -Parent $verifiedFile) -eq $pictures) 'Default image destination did not use Pictures.'
    Require (Test-Path -LiteralPath $verifiedFile) 'The default gallery file was not created.'
    $before = @(Get-ChildItem -LiteralPath $pictures -File).Count
    $defaultHash = (Get-FileHash -LiteralPath $verifiedFile).Hash

    $clipboardBefore = [DropcordClipboardCheck]::GetClipboardSequenceNumber()
    $usage = Invoke-Acceptance @()
    Require ($usage.Body -match 'drop <url>') 'Running without arguments did not print usage.'
    $null = Invoke-Acceptance @('--copy') 2
    Require ([DropcordClipboardCheck]::GetClipboardSequenceNumber() -eq $clipboardBefore) 'A command without a URL changed the clipboard.'
    $copied = Invoke-Acceptance @("$Base/direct.png", '--copy')
    $imagePaths = @([System.Windows.Forms.Clipboard]::GetFileDropList())
    Require ($imagePaths.Count -eq 1 -and (Test-Path -LiteralPath $imagePaths[0])) 'CF_HDROP did not survive exit.'
    Require ((Get-FileHash -LiteralPath $imagePaths[0]).Hash -eq $defaultHash) 'Clipboard file contents differ.'
    Require ([DropcordClipboardCheck]::CheckImage()) 'CF_DIBV5 dimensions or alpha did not survive exit.'
    Require (@(Get-ChildItem -LiteralPath $pictures -File).Count -eq $before) 'Clipboard delivery wrote a gallery file.'
    "Image clipboard delivery after process exit, including alpha, passed in $([math]::Round($copied.Milliseconds, 1)) ms."

    $prior = [DropcordClipboardCheck]::GetClipboardSequenceNumber()
    $null = Invoke-Acceptance @("$Base/fake.png", '--copy') 8
    Require ([DropcordClipboardCheck]::GetClipboardSequenceNumber() -eq $prior) 'Failed retrieval changed the clipboard.'
    $lease = [DropcordClipboardCheck]::HoldClipboard()
    try {
        $null = Invoke-Acceptance @("$Base/direct.png", '--copy') 10
    } finally {
        $lease.Dispose()
    }
    Require ([DropcordClipboardCheck]::GetClipboardSequenceNumber() -eq $prior) 'Clipboard contention changed active data.'
    'Failed retrieval and clipboard contention preserved the existing clipboard.'

    $null = Invoke-Acceptance @("$Base/signed?media=a%2Fb%2Bc&v=1", "$Base/stream/silent.mp4", '--copy')
    $paths = @([System.Windows.Forms.Clipboard]::GetFileDropList())
    $valid = $paths.Count -eq 2 -and (Test-Path -LiteralPath $paths[0]) -and (Test-Path -LiteralPath $paths[1])
    Require $valid 'The multi-file clipboard contents did not survive exit.'
    Require ([IO.Path]::GetExtension($paths[1]) -eq '.mp4') 'The clipboard batch lost its video file.'
    $unicodeName = [string][char]0x00C7 + 'i' + [char]0x00E7 + 'ek.png'
    Require ((Split-Path -Leaf $paths[0]) -eq $unicodeName) 'The clipboard lost the Unicode filename.'
    $activeLease = Get-Item -LiteralPath (Join-Path (Split-Path -Parent $paths[0]) '.lease') -Force
    $oldLease = Get-Item -LiteralPath (Join-Path (Split-Path -Parent $imagePaths[0]) '.lease') -Force
    $activeLease.LastWriteTimeUtc = [datetime]::UtcNow.AddDays(-8)
    $oldLease.LastWriteTimeUtc = [datetime]::UtcNow.AddDays(-8)
    $null = Invoke-Acceptance @('--clean')
    Require (Test-Path -LiteralPath $paths[0]) 'Cleanup deleted an active clipboard file.'
    Require (-not (Test-Path -LiteralPath $imagePaths[0])) 'An expired unreferenced clipboard file survived cleanup.'
    'Multiple clipboard files and active-cache protection passed.'

    if ($LeaveImage) {
        $null = Invoke-Acceptance @("$Base/signed?media=a%2Fb%2Bc&v=1", '--copy')
        'A fresh image file is on the clipboard for Ctrl+V acceptance.'
    }
} finally {
    if ($verifiedFile -and (Split-Path -Parent $verifiedFile) -eq $pictures) {
        Remove-Item -LiteralPath $verifiedFile
    }
    if (-not $LeaveImage) {
        if ($initial) {
            [System.Windows.Forms.Clipboard]::SetDataObject($initial, $true)
        } else {
            [System.Windows.Forms.Clipboard]::Clear()
        }
    }
}
