<p align="center">
  <img src="docs/assets/dropcord.png" alt="Dropcord" width="100%">
</p>

<p align="center">
  Save public media from a link or copy it straight to the Windows clipboard.
</p>

<p align="center">
  <strong><a href="https://github.com/emillvl/Dropcord/releases/download/v0.4.1/Dropcord-0.4.1-windows-x64.zip">Download for Windows x64</a></strong>
  &nbsp; · &nbsp; <a href="https://github.com/emillvl/Dropcord/releases/tag/v0.4.1">v0.4.1</a>
  &nbsp; · &nbsp; <a href="#commands">Commands</a>
  &nbsp; · &nbsp; <a href="#supported-media">Supported media</a>
  &nbsp; · &nbsp; <a href="#troubleshooting">Troubleshooting</a>
</p>

## First download

1. Download the Windows x64 ZIP above, right-click it and choose **Extract All**.
2. Open the extracted folder and double-click **`Dropcord.cmd`**.
3. At the `dropcord>` prompt, try this sample video from MDN.

```cmd
drop "https://mdn.github.io/shared-assets/videos/flower.mp4"
```

Open **Videos** to find the clip. Dropcord sends stills and animations to **Pictures** and audio to **Music**. To save the same clip in a folder of your choice, add `--out`.

```cmd
drop "https://mdn.github.io/shared-assets/videos/flower.mp4" --out ".\Media"
```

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

### Try the clipboard

Run this command, then press **Ctrl+V** in Paint or File Explorer.

```cmd
drop "https://images-assets.nasa.gov/image/as11-40-5903/as11-40-5903~medium.jpg" --copy
```

Paint gets the image. File Explorer gets the JPEG file. Both work after Dropcord exits.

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

## Build from source

From the repository root, run these commands in PowerShell 7 on Windows x64.

```powershell
.\scripts\build.ps1
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check
.\.venv\Scripts\python.exe -m mypy src
```

The build uses the pinned dependencies and checksums in [packaging](packaging). If the inputs and wheels are already cached, run `.\scripts\build.ps1 -Offline`. The build writes the ZIP and checksum to `dist`. To try the built runtime in `dist\Dropcord`, launch `Dropcord.cmd` from the repository root.

## License

Dropcord’s source is licensed under [Apache 2.0](LICENSE). Bundled tools retain their own licenses. The Windows ZIP includes third-party notices and the gallery-dl 1.32.23 source archive. Review the [dependency and license records](docs/DEPENDENCIES.md) before redistributing the package.

[Release notes](docs/RELEASE_NOTES.md) · [Performance measurements](docs/PERFORMANCE.md) · [Report an issue](https://github.com/emillvl/Dropcord/issues)
