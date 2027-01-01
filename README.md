<p align="center">
  <img src="docs/assets/dropcord.png" alt="Dropcord" width="100%">
</p>

<p align="center">
  <a href="https://github.com/emillvl/Dropcord/releases/tag/v0.4.1"><img src="docs/assets/release.svg" alt="Release v0.4.1"></a>
  <a href="#first-download"><img src="docs/assets/windows.svg" alt="Platform Windows x64"></a>
  <a href="#first-download"><img src="docs/assets/package.svg" alt="Package Portable"></a><br>
  <a href="docs/ACCEPTANCE.md"><img src="docs/assets/tests.svg" alt="v0.4.1 tests 103 passed"></a>
  <a href="LICENSE"><img src="docs/assets/license.svg" alt="Source license Apache 2.0"></a>
</p>

<p align="center">
  Save public media from a link or copy it straight to the Windows clipboard.
</p>

<p align="center">
  <strong><a href="https://github.com/emillvl/Dropcord/releases/download/v0.4.1/Dropcord-0.4.1-windows-x64.zip">Download for Windows x64</a></strong>
  &nbsp; · &nbsp; <a href="#commands">Commands</a>
  &nbsp; · &nbsp; <a href="#supported-media">Supported media</a>
  &nbsp; · &nbsp; <a href="#scripting">Scripting</a>
  &nbsp; · &nbsp; <a href="#troubleshooting">Troubleshooting</a>
</p>

## First download

1. Download the Windows x64 ZIP above, right-click it and choose **Extract All**.
2. Open the extracted folder and double-click **`Dropcord.cmd`**.
3. At the `dropcord>` prompt, try this sample video from MDN.

```cmd
drop "https://mdn.github.io/shared-assets/videos/flower.mp4"
```

![Example terminal session showing the sample MP4 saved in the user's Videos folder](docs/assets/session.svg)

Open **Videos** to find the clip. Dropcord sends stills and animations to **Pictures** and audio to **Music**. To save the same clip in a folder of your choice, add `--out`.

```cmd
drop "https://mdn.github.io/shared-assets/videos/flower.mp4" --out ".\Media"
```

If `flower.mp4` already exists, Dropcord saves `flower (2).mp4` and leaves the first copy alone. Check the `Saved:` line for the full path.

The folder is portable. Keep `Dropcord.cmd` beside `bin` when you move it. The ZIP includes Python, FFmpeg, the media extractors and a browser for pages that need one. The launcher sets `PATH` only for the window it opens.

<details>
<summary>Verify the ZIP before extracting it</summary>

Open PowerShell in the folder containing the ZIP and run the following command.

```powershell
Get-FileHash .\Dropcord-0.4.1-windows-x64.zip -Algorithm SHA256
```

Compare the hash with the [published SHA-256 checksum](https://github.com/emillvl/Dropcord/releases/download/v0.4.1/Dropcord-0.4.1-windows-x64.zip.sha256). If they differ, discard the ZIP. The extracted folder also contains a `SHA256SUMS` file for individual files.

</details>

## Commands

Replace `<url>` with the complete link, including any query parameters. Keep the quotes. Choose one option per URL.

| Command | Result |
| :--- | :--- |
| `drop "<url>"` | Save to the Windows folder for that media type. |
| `drop "<url>" --out "D:\Media"` | Save to a specific folder. Relative paths start in the current working directory. |
| `drop "<url>" --copy` | Put the downloaded files on the clipboard. |
| `drop "<url>" --info` | Inspect the available media without saving it. |
| `drop --clean` | Remove expired files from the temporary cache. |
| `drop --help` | Show commands and examples in the terminal. |

### Inspect a post before downloading

Use `--info` to check what Dropcord found. For a carousel, look for the item numbers. For video, look for the resolution, frame rate, duration and codecs. The details depend on what the source provides.

```cmd
drop "https://mdn.github.io/shared-assets/videos/flower.mp4" --info
```

This still contacts the source. It stops before saving the media.

### Try the clipboard

Run this command, then press **Ctrl+V** in Paint or File Explorer.

```cmd
drop "https://images-assets.nasa.gov/image/as11-40-5903/as11-40-5903~medium.jpg" --copy
```

![One JPEG on the clipboard pastes as image pixels in Paint or as the original file in File Explorer](docs/assets/clipboard.svg)

You can close Dropcord before you paste. If you need the original JPEG for an attachment, paste it into a folder first.

| What you copy | What you can paste |
| :--- | :--- |
| One compatible still | The image itself or the original file |
| Animation or audio | A file, in an app that accepts file pastes |
| Collection without video | All supported files together, in source order |
| Video or a collection with video | Use `drop "<url>"` or `--out` to save it instead |

Dropcord waits for the whole collection before updating the clipboard. When saving to disk, it keeps successful downloads and reports which items failed. You can’t select individual carousel items in v0.4.1.

<details>
<summary>How long do copied files stay on disk?</summary>

Dropcord stores temporary files under `%LOCALAPPDATA%\Dropcord`. Cleanup leaves files on the current clipboard alone. Once a maintenance pass finds that the clipboard no longer references a file, Dropcord keeps it for at least another 24 hours. Run `drop --clean` to remove eligible files.

</details>

## Supported media

| Source | What you can save |
| :--- | :--- |
| Instagram | Photos, Reels and carousels in post order |
| Pinterest | Images, GIFs and videos from public pins, including short links |
| YouTube | Videos with separate audio and video tracks merged into one file |
| X | Photos and videos from public posts |
| Direct links | Images, animations, video and audio. Direct downloads preserve the original bytes. |
| Other public pages | Media that Dropcord can discover on the page, including tested examples from Flickr and the Internet Archive |

The [Windows acceptance record](docs/ACCEPTANCE.md) lists the samples tested for v0.4.1. The maintainer confirmed Pinterest video downloads separately. See [compatibility notes](docs/COMPATIBILITY.md) for site restrictions and cases tested with local fixtures.

<details>
<summary>File formats and streams</summary>

- **Images and animations** include JPEG, PNG, APNG, GIF, WebP, AVIF, BMP and TIFF. HEIC support depends on the file and bundled decoder.
- **Video and audio** include MP4, MKV, WebM, MOV, MP3, AAC, WAV, FLAC and Ogg when the bundled FFmpeg build supports the codecs.
- **Streaming media** can be assembled from compatible, unencrypted HLS and DASH streams with a defined end. Dropcord keeps the original codecs.

</details>

## Privacy and access

Copying a link does nothing on its own. Dropcord requests the URL when you run a command. It uses anonymous requests and opens a fresh, isolated browser context when a page needs rendering. It leaves your personal browser profile, cookies and saved logins alone.

Use links you have permission to download. A post that opens in your signed-in browser may still require authentication, human verification or access that Dropcord doesn’t have.

## Troubleshooting

| Symptom | What to do |
| :--- | :--- |
| Windows can’t find `drop` | Open `Dropcord.cmd` from the extracted folder. If the launcher can’t find `bin\drop.exe`, extract the full release ZIP again. |
| A link works in your browser but fails in Dropcord | Run `drop "<url>" --info` to check for access restrictions. For an expired media link, try the original public post. |
| A paste does nothing | Try File Explorer. Some apps accept image pixels but can’t paste files. |
| A URL contains a literal `%NAME%` | Command Prompt expands environment variables even inside double quotes. From the extracted folder, use PowerShell with single quotes, as in `.\bin\drop.exe '<url>'`. |

For redacted diagnostics on standard error, run `set DROPCORD_DIAGNOSTICS=1` in the Dropcord window and repeat the command. Use `set NO_COLOR=1` for plain output. Closing the window clears those session settings.

## Scripting

From PowerShell in the extracted folder, call `bin\drop.exe` directly. To save several links, put one URL per line in `links.txt`. This example skips blank lines, saves each download to the same folder and reports failures by line number in its warnings.

```powershell
$line = 0
foreach ($url in Get-Content -LiteralPath .\links.txt -Encoding utf8) {
    $line++
    if ([string]::IsNullOrWhiteSpace($url)) { continue }
    & .\bin\drop.exe ($url.Trim()) --out ".\Media"
    $code = $LASTEXITCODE
    if ($code -eq 130) { break }
    if ($code -ne 0) { Write-Warning "Line $line returned exit code $code." }
    if ($code -eq 5) { break }
}
```

The loop stops on cancellation or a rate limit. If a collection returns `13`, check which files were saved before running the same line again. A second run can create numbered copies.

<details>
<summary>Exit codes</summary>

| Code | Meaning |
| ---: | --- |
| 0 | Command completed successfully |
| 2 | Invalid command or arguments |
| 3 | No usable media found |
| 4 | Access restricted, sign-in required or human verification requested |
| 5 | Rate limit reached |
| 6 | Network failure or timeout |
| 7 | Local storage or cache error |
| 8 | Invalid or incomplete media |
| 9 | Output folder or destination error |
| 10 | Clipboard unavailable or unsupported media for copying |
| 11 | Media processing failed |
| 12 | Internal error |
| 13 | One or more collection items failed |
| 14 | Dependency error |
| 15 | Expired media link |
| 130 | Cancelled |

[Exit code definitions](src/dropcord/errors.py)

</details>

<details>
<summary>Timeouts and cache settings</summary>

| Environment variable | Default | Accepted range |
| --- | ---: | ---: |
| `DROPCORD_HTTP_TIMEOUT` | 15 seconds | 1–120 seconds |
| `DROPCORD_JOB_TIMEOUT` | 1,800 seconds | 5–43,200 seconds |
| `DROPCORD_CACHE_TARGET_MIB` | 2,048 MiB | 1–1,048,576 MiB |

The HTTP timeout applies to network operations. The job timeout covers the entire lookup and download. The cache target guides cleanup. Files still on the clipboard can keep the cache above that target.

For example, run `set DROPCORD_JOB_TIMEOUT=3600` in the Dropcord prompt to allow up to an hour per job in that window.

[Runtime settings](src/dropcord/app.py)

</details>

## Build from source

From the repository root, run these commands in PowerShell 7 on Windows x64.

```powershell
.\scripts\build.ps1
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check
.\.venv\Scripts\python.exe -m mypy src
```

The build uses the pinned dependencies and checksums in [packaging](packaging). If the inputs and wheels are already cached, run `.\scripts\build.ps1 -Offline`. The build writes the ZIP and checksum to `dist`. To try the built runtime in `dist\Dropcord`, launch `Dropcord.cmd` from the repository root.

### Performance

In a local Windows 11 test, Dropcord saved a WAV just over 2 GiB in 6.05 seconds with a peak working set of 52.6 MiB. The temporary file and the destination copy together used about 4 GiB of disk space. Allow room for both when saving large files.

The test used a local server, so the timing excludes internet and hosting delays. See the [benchmark setup and results](docs/PERFORMANCE.md) for the hardware, sample sizes and timings.

## License

Dropcord’s source is licensed under [Apache 2.0](LICENSE). Bundled tools retain their own licenses. The Windows ZIP includes third-party notices and the gallery-dl 1.32.23 source archive. Review the [dependency and license records](docs/DEPENDENCIES.md) before redistributing the package.

[Release notes](docs/RELEASE_NOTES.md) · [Report an issue](https://github.com/emillvl/Dropcord/issues)
