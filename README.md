# Dropcord

Dropcord is a Windows command-line utility for saving media you have permission to download. It accepts direct HTTP and HTTPS URLs, discovers downloads on ordinary webpages, and uses dedicated resolvers for selected public media APIs. It saves original files and can place them on the Windows clipboard for Ctrl+V.

## Run Dropcord

Open a new Command Prompt or PowerShell window and type drop. The installed command works from any directory once its folder is on your user Path. If you have the Dropcord Terminal shortcut, open it from the Start menu to get a command prompt with the same help.

~~~console
drop
drop --version
drop "https://pbs.twimg.com/media/FLe9Yu1XsAMMw96?format=jpg&name=900x900"
~~~

Supply the source URL as a command argument. Use --copy after a URL to put the resulting file on the clipboard.

To paste an entire URL at the prompt, run drop with a hyphen in place of the URL. This works with links containing an ampersand in Command Prompt, since Dropcord reads the pasted line directly.

~~~console
drop - --copy
~~~

Paste the URL when Dropcord prints Paste URL and press Enter. Use drop - for a regular save or drop - --info to see the media the source supplies.

## Install

Extract the Windows x64 release ZIP to a directory you control. Run drop.exe from the extracted directory in PowerShell.

~~~powershell
.\drop.exe --version
.\drop.exe 'https://openverse.org/image/9dd20162-ac3e-4442-ac1d-87014d785329'
~~~

Check the ZIP against its companion SHA-256 file with Get-FileHash -Algorithm SHA256. The package runs with the Windows system libraries. Split audio and video streams can require FFmpeg as described below.

To use drop from any terminal, check for an existing command with Get-Command drop, drop.exe -All. If the name is free, add the extracted directory to your user Path and reopen the terminal.

## Run from this repo

### PowerShell

~~~powershell
.\drop.ps1 --help
.\drop.ps1 'https://openverse.org/image/9dd20162-ac3e-4442-ac1d-87014d785329'
.\drop.ps1 'https://openverse.org/image/9dd20162-ac3e-4442-ac1d-87014d785329' --copy
~~~

Use PowerShell 7 for these commands. If Windows PowerShell blocks scripts, use the batch launcher from Command Prompt.

### Command Prompt

~~~bat
drop.cmd --help
drop.cmd "https://openverse.org/image/9dd20162-ac3e-4442-ac1d-87014d785329"
drop.cmd "https://openverse.org/image/9dd20162-ac3e-4442-ac1d-87014d785329" --copy
~~~

Both launchers accept the same options as drop.exe. They look for the executable next to the launcher, in the repo's Release output, then in the per-user Dropcord bin directory.

## Commands

| Command | Result |
| --- | --- |
| drop &lt;url&gt; | Save to Dropcord inside the Windows Pictures, Videos, or Music Known Folder. |
| drop | Print usage. |
| drop - | Read one URL from the terminal or standard input and save its media. |
| drop &lt;url&gt; --copy | Put the downloaded file on the Windows clipboard. |
| drop &lt;url&gt; --out &lt;directory&gt; | Save to a custom directory, creating it if needed. |
| drop &lt;url&gt; --info | List available representations and the metadata the source supplies. |
| drop &lt;url&gt; --all | Get one representation of each relevant item in a supported collection. |
| drop --clean | Remove expired temporary parts from the default folders and expired, unreferenced clipboard files. |
| drop --version | Print the current version. |
| drop --help | Print the available commands. |

Quote each URL, especially when it contains an ampersand. A command can take up to 64 URLs. Dropcord processes up to three jobs concurrently. Ctrl+C cancels work in progress. Ordinary saves report completed items even if another item fails. A clipboard batch is prepared in full before it replaces the clipboard.

~~~powershell
drop 'https://archive.org/details/CarteDesDolmensEtHaouanetsDeBjaEtSesEnvirons.Tunisie' --info
drop 'https://openverse.org/image/9dd20162-ac3e-4442-ac1d-87014d785329' --copy
drop 'http://localhost:8443/album' --all --out '.\Album'
~~~

Dropcord uses the available resolution, frame rate, and bitrate to choose between variants of one item. If separate items have the same relevance, an interactive terminal can prompt for a choice. Redirected runs pick the first ranked item. Existing output files are preserved with numbered suffixes.

## Sources and formats

The [compatibility matrix](COMPATIBILITY.md) includes actual results, authorized test material, and provider-specific limits.

- **Direct files** include JPEG, PNG, APNG, GIF, WebP, AVIF, HEIF, HEIC, BMP, TIFF, MP4, MOV, MKV, WebM, AVI, MPEG, MPEG-TS, MP3, WAV, FLAC, AAC, M4A, Ogg, and Opus. Native clipboard image support depends on the Windows codecs available on the PC.
- **Webpages** can expose media through download links, HTML media elements and responsive images, Open Graph, JSON-LD, and standard enclosures. A download signal or a recognized license must accompany page discovery. Dropcord ranks media associated with the main content and filters out common incidental assets. Creator credit and a recognized license are shown when available.
- **Streams** include finite, clear HLS playlists and single-period static DASH. Dropcord supports compatible MPEG-TS and fragmented MP4 segment layouts. It can combine separate compatible audio and video tracks with FFmpeg stream copying. DASH coverage includes SegmentList and finite SegmentTemplate timelines. Live, encrypted, and unsupported segmented layouts return an error.

Use a direct or signed URL only when you have permission to retain the file. Dropcord honors server access denials and recognized download-disabled declarations. It leaves site scripts unexecuted. Direct URL resolution follows HTTP and HTTPS redirects with TLS verification and network-address checks. Explicit loopback URLs are supported within the origin supplied to the command. Public URLs cannot redirect into loopback or private networks.

For X, Instagram, and other recognized platforms, Dropcord checks the response for direct files, explicit download links, and licenses attached to individual media. Playback access alone does not authorize a download. See the [compatibility matrix](COMPATIBILITY.md) for live results and provider limits.

For split audio and video, set DROPCORD_FFMPEG in your shell to the full path of a trusted ffmpeg.exe. Dropcord feeds FFmpeg validated local media and asks it to stream-copy into MP4. The ordinary download and clipboard commands run standalone.

~~~powershell
$env:DROPCORD_FFMPEG = 'C:\Tools\ffmpeg\bin\ffmpeg.exe'
~~~

## Clipboard

File Explorer and other file-aware targets can receive the original file through CF_HDROP. When Windows Imaging Component can decode a single still image within the clipboard size limit, Dropcord also supplies CF_DIBV5 with alpha. Video, audio, animation, or multiple files use file clipboard delivery.

Clipboard-only files live under %LOCALAPPDATA%\Dropcord\Clipboard. Dropcord retains their backing files after it exits so you can paste them later. Unreferenced batches expire after seven days. Current clipboard references and in-progress batches are retained during cleanup. Dropcord marks its clipboard transfers for exclusion from Windows Clipboard History and cloud synchronization. Clipboard-only delivery uses temporary disk space.

A failed retrieval leaves the clipboard unchanged. If the clipboard is busy when it is time to copy, free it and run the command again. Each receiving application chooses which clipboard formats it supports.

## Build and test

Install the Visual Studio 2022 C++ build tools, a Windows SDK, Git, and CMake 3.28 or newer. This release was built with CMake 4.1.2 and MSVC 19.44. The dependency configuration pins source archives by SHA-256. Build in a Windows terminal using the x64 preset.

~~~powershell
cmake --preset windows-x64
cmake --build --preset release
ctest --preset release
.\scripts\package.ps1
~~~

The test target uses C++ and CTest. Install PowerShell 7 and Node.js 22.2 or newer for the reproducible HTTP fixture suite. PowerShell and Node.js are development tools. To include the optional stream fixture suite, configure the preset with -DDROPCORD_TEST_FFMPEG pointing to a trusted ffmpeg.exe and rerun the build and CTest.

See [Dependencies](DEPENDENCIES.md), [Windows acceptance results](ACCEPTANCE.md), [Performance](PERFORMANCE.md), and [Release notes](RELEASE_NOTES.md).

## Troubleshooting

| Result | What to check |
| --- | --- |
| No supported media | Try --info. Check that the page offers an authorized file or supply its legitimate download URL. |
| Access denied or expired | Obtain a current download link from the source. |
| Rate limited | Wait for the interval reported by the server before trying again. |
| Timeout | Check the network connection. DROPCORD_CONNECT_TIMEOUT_MS, DROPCORD_METADATA_TIMEOUT_MS, and DROPCORD_IDLE_TIMEOUT_SECONDS can adjust per-process limits. The defaults are 8 s, 15 s, and 15 s. |
| Invalid media | The server may have returned an error document, an unsupported format, or a truncated file. |
| Clipboard busy | Close or release the application holding the clipboard, then retry. |

Temporary parts are eligible for cleanup after one day. Dropcord checks the default media destinations on normal save runs and checks a custom directory when it is reused. A server with a stable strong ETag and range support can resume an interrupted transfer within the current invocation.

Exit codes are 0 for success, 2 for command or URL errors, 3 for unavailable or unsupported resources, 4 for authorization, 5 for rate limits, 6 for network failures, 7 for storage, 8 for media validation, 9 for destination errors, 10 for clipboard errors, 11 for processing, 12 for internal errors, and 130 for cancellation.
