# Dropcord

Dropcord is a portable Windows x64 command-line tool for saving media you have permission to download. Open `Dropcord.cmd`, enter a command with the complete URL, and press Enter. Copying a link by itself leaves Dropcord idle.

## Run Dropcord

For the local build, double-click `Dropcord.cmd` in the repository root. It uses the runtime in `dist\Dropcord`.

For a portable ZIP, extract the entire archive and double-click its `Dropcord.cmd`. Keep `bin` and `bin\_internal` together. Relative `--out` paths resolve from the directory shown by `cd` at the `dropcord>` prompt.

```cmd
drop "<url>"
drop "<url>" --copy
drop "<url>" --out "<directory>"
drop "<url>" --info
drop --clean
drop --help
```

| Command | Result |
| --- | --- |
| `drop "<url>"` | Save images and animations in Pictures, video in Videos, and permitted audio in Music. Dropcord uses the configured Windows Known Folder. |
| `--copy` | Prepare supported files for pasting. Use default save or `--out` for videos and collections containing video. |
| `--out` | Create the requested directory if needed and save there. Existing filenames are preserved with numbered suffixes. |
| `--info` | Inspect available formats, dimensions, codecs, durations and sizes when the source provides them. Uses metadata, manifests and bounded probes. |
| `--clean` | Check for expired managed files and report reclaimed space. Runs locally. |
| `--help` | Show the command forms and examples. |

```cmd
drop "https://upload.wikimedia.org/wikipedia/commons/0/07/Honeycrisp-Apple.jpg" --out ".\Apples"
drop "https://mdn.github.io/shared-assets/videos/flower.mp4" --info
```

You can also run `C:\Tools\Dropcord\bin\drop.exe --help` directly. The application bundles Python, media tools, and the headless browser. It requires an Internet connection for remote sources.

### URLs in Command Prompt

Use double quotes around the whole link, including a Markdown link wrapper if present. Dropcord keeps the original argument and only unwraps a complete Markdown link with a clear destination. It preserves the supplied query order, repeated keys, escape sequences, and fragment during parsing. HTTP requests carry the query and omit the fragment as required by HTTP. Unicode characters may be encoded for transport by the HTTP client.

The launcher disables delayed expansion, which preserves `!` at its prompt. `cmd.exe` expands `%NAME%` references before Dropcord receives arguments, even inside quotes. Batch files apply additional percent expansion, so double literal percent signs there. For a URL containing a literal `%NAME%` pattern that collides with a defined variable, invoke `drop.exe` from PowerShell using a single-quoted argument. Dropcord cannot recover characters the shell has already changed.

## Sources and output

Dropcord checks direct responses by file signature and validates files before delivery. For a post or video page, it checks dedicated resolvers and the bundled yt-dlp and gallery-dl extractors for the requested item. It also looks for offered download links, recognized licenses, structured metadata and relevant embeds through generic page discovery. On permitted dynamic pages, an isolated headless browser can inspect same-origin scripts and the rendered page.

Images and animations include JPEG, PNG, APNG, GIF, WebP, AVIF, BMP and TIFF. The bundled media tools inspect compatible MP4, MOV, MKV, WebM, AVI, MPEG, MP3, WAV, AAC, FLAC, Ogg and related containers. HEIC depends on the bundled decoder and the file layout. Dropcord preserves original file bytes for direct transfers. It assembles supported finite clear HLS and static DASH with stream copy, and chooses one representation per intended item. See the [source compatibility matrix](docs/COMPATIBILITY.md) for verified results.

Retrieve media you have permission to keep. Dropcord uses anonymous requests and limits transient guest request data to the relevant platform endpoints. It respects access denials, rate limits, protected streams and reported download controls.

## Clipboard and cache

Use Ctrl+V in a compatible receiving app after the command exits. File-aware apps can receive the actual files through `CF_HDROP`. A compatible single still image also provides `CF_DIBV5` with alpha. Animation, permitted audio, and supported collections use the original files. Paste support varies by app.

The cache lives under `%LOCALAPPDATA%\Dropcord`. Backing files stay available while referenced by the current clipboard. Once a later maintenance run first confirms that a file has been released, retention lasts at least 24 hours. Cleanup also checks old abandoned staging jobs and defers uncertain or locked files. The 2 GiB cache target is soft. Permanent outputs and legacy clipboard backing files are outside the Python registry's cleanup scope. An existing prototype registry stays in place, with new state in `state\registry-python.sqlite`. Clipboard history and delayed consumers can refer to files beyond the retention period.

Failed retrieval and failed preparation leave the previous clipboard intact. If Windows fails after the clipboard has been cleared for publication, Dropcord reports that specific failure. A partially successful file save reports its completed files and failed items. Clipboard collections require every item to finish before publication.

## Build and test

From Windows x64 PowerShell 7, run:

```powershell
.\scripts\build.ps1
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests scripts
.\.venv\Scripts\python.exe -m mypy src/dropcord
```

The build uses the inputs and dependency locks in `packaging/`. It fetches SHA-256-pinned CPython 3.13.17, FFmpeg, Chromium and hash-locked wheels into project-local directories. `-Offline` rebuilds from cached inputs. Build runs and tool caches live under `.build`. The build creates a ZIP and companion SHA-256 file in `dist` and tests the extracted launcher from a moved path with a system-only PATH and a competing command in the working directory. The ZIP also includes a file-level `SHA256SUMS` manifest. Component sources and notices are recorded in [Dependencies](docs/DEPENDENCIES.md).

## Troubleshooting

| Result | What to check |
| --- | --- |
| No supported downloadable media | Use `--info` or obtain the source's offered direct download. Site playback may be available separately. |
| Authentication required | The response or extractor indicates that the attempted route requires sign-in. |
| Bot verification required | The source returned a human verification challenge for the attempted route. |
| Access denied or expired | Use a current link supplied through a download you are authorized to make. |
| Rate limited | Wait for any interval the source reports. |
| Network timeout | `DROPCORD_HTTP_TIMEOUT` and `DROPCORD_JOB_TIMEOUT` set per-operation and overall limits in seconds. Defaults are 15 and 1800. |
| Missing component | Re-extract the complete ZIP and keep the runtime folders together. |
| Clipboard busy | Allow the receiving app to release the clipboard before retrying. |

Set `DROPCORD_CACHE_TARGET_MIB` to adjust the soft cache target. Set `DROPCORD_DIAGNOSTICS=1` to show redacted stage outcomes on stderr. Diagnostic output omits URLs and credentials.

Exit codes are `0` for complete success, `2` for usage, `3` for unavailable or unsupported media, `4` for access restrictions, `5` for rate limits, `6` for network failures, `7` for storage, `8` for invalid media, `9` for destination errors, `10` for clipboard errors, `11` for processing, `12` for internal failures, `13` for partial delivery, `14` for missing components, `15` for expired resources, and `130` for cancellation.

See the [Windows acceptance record](docs/ACCEPTANCE.md), [performance measurements](docs/PERFORMANCE.md), and [release notes](docs/RELEASE_NOTES.md).
