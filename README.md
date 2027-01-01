# Dropcord

Dropcord downloads supported public media from a URL on Windows x64. It saves images, animations, video, and audio, and can copy supported files to the Windows clipboard.

## Run Dropcord

1. Download [Dropcord v0.4.1 for Windows x64](https://github.com/emillvl/Dropcord/releases/download/v0.4.1/Dropcord-0.4.1-windows-x64.zip).
2. Right-click the ZIP and choose **Extract All**.
3. In the extracted `Dropcord-0.4.1-windows-x64` folder, double-click `Dropcord.cmd`.

Keep `Dropcord.cmd` and the `bin` folder together. The package includes Python, the extractors, FFmpeg, and the browser it uses to inspect supported pages. It runs under a standard Windows account. The launcher sets PATH for its own Command Prompt session.

For a local checkout with the built runtime under `dist\Dropcord`, use the `Dropcord.cmd` in the repository root.

| Command | What it does |
| --- | --- |
| `drop "<url>"` | Save to the default Windows media folder. Images and animations go to Pictures, video to Videos, and audio to Music. |
| `drop "<url>" --copy` | Download and copy supported files to the clipboard. |
| `drop "<url>" --out "<directory>"` | Save to a folder you choose. Relative paths start at the prompt's working directory. Existing files keep their names. |
| `drop "<url>" --info` | Show available media details without saving a file. |
| `drop --clean` | Remove eligible files from Dropcord's temporary cache. |
| `drop --help` | Show the command reference and examples. |

```cmd
drop "https://mdn.github.io/shared-assets/videos/flower.mp4"
drop "https://images-assets.nasa.gov/image/as11-40-5903/as11-40-5903~medium.jpg" --copy
drop "https://mdn.github.io/shared-assets/videos/flower.mp4" --out ".\Media"
```

Put double quotes around the complete URL. Command Prompt expands `%NAME%` even inside quotes. If that pattern is part of the literal link, pass the URL to `drop.exe` from PowerShell in single quotes.

## Compatibility

Windows release checks saved a YouTube video with merged audio, Instagram Reels and photos, an Instagram carousel, X photos and video, and Pinterest JPEG and GIF files. They also saved direct NASA and MDN media, a Project Apollo Archive photo through page discovery, and an Internet Archive JPEG. The [acceptance results](docs/ACCEPTANCE.md) include sample coverage, and the [compatibility notes](docs/COMPATIBILITY.md) record site-specific results and limits.

Supported images include JPEG, PNG, APNG, GIF, WebP, AVIF, BMP, and TIFF. HEIC depends on the file and bundled decoder. FFmpeg handles compatible video and audio formats such as MP4, MKV, WebM, MOV, MP3, AAC, WAV, FLAC, and Ogg. Direct saves preserve the downloaded bytes. Supported unencrypted, finite HLS and DASH streams can be assembled with their original codecs.

Pinterest video metadata resolved in live checks. Video file delivery on those pins remains unverified. Mixed carousels and multi-item Pinterest pins have controlled test coverage. Site restrictions, rate limits, and expiring links can affect individual downloads.

## Clipboard and cache

Paste copied files after Dropcord exits. A compatible single still image also supplies a native Windows image format. Animations, audio, and supported collections are pasted as files, so the receiving app needs to accept file pastes. Use a save command for video and collections containing video.

Temporary files live under `%LOCALAPPDATA%\Dropcord`. Cleanup keeps files referenced by the current clipboard. After maintenance first confirms that a file is no longer referenced, the cache keeps it for at least 24 more hours. A collection is copied only once every item is ready. A partial file save reports the files that succeeded and the items that failed.

## Privacy and access

Dropcord starts only when you give it a URL or a command. Copying a link to the clipboard leaves it idle. Media retrieval runs independently of your browser and account. Dropcord uses anonymous requests, keeps guest request data scoped to the source lookup, and renders eligible pages in an isolated browser with a fresh context. Your personal browser data and login credentials stay outside Dropcord.

If a site requires sign-in, human verification, or denies access, Dropcord reports the restriction. Use links you have permission to download. Set `DROPCORD_DIAGNOSTICS=1` for redacted details on stderr. Set `NO_COLOR=1` for plain terminal output.

## Build

Run these commands in Windows x64 PowerShell 7 from the repository root.

```powershell
.\scripts\build.ps1
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check
.\.venv\Scripts\python.exe -m mypy src
```

The build uses the checksummed inputs and dependency locks in `packaging`. Use `-Offline` when the inputs and wheels are already cached. The build writes the ZIP and its SHA-256 checksum to `dist`. The ZIP contains its own `SHA256SUMS` file for checking the extracted contents.

Dropcord's source uses the [Apache License 2.0](LICENSE). The Windows ZIP includes third-party notices. Review the bundled dependencies' redistribution terms before publishing the ZIP. See the [release notes](docs/RELEASE_NOTES.md) and [dependency and license records](docs/DEPENDENCIES.md).
