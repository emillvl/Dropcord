# Dependencies

The Windows x64 build uses CPython 3.13.17 from the official NuGet package. In the source tree, `packaging/build-inputs.json` records the exact input URLs and SHA-256 hashes. The two requirements locks in `packaging/` list each wheel and its SHA-256. Runtime dependencies are separated from packaging, lint, type-check and test tools. [CPython Windows distribution](https://docs.python.org/3.13/using/windows.html#the-nuget-org-packages)

| Runtime component | Responsibility | License or notice |
| --- | --- | --- |
| CPython and SQLite | Frozen interpreter and persistence | Python Software Foundation license and bundled notices |
| HTTPX, HTTPcore, AnyIO, Beautiful Soup | HTTP, async socket integration and bounded HTML inspection | BSD and MIT licenses |
| defusedxml | Hardened DASH XML parsing | Python Software Foundation license |
| Pillow | Image validation and native clipboard image buffers | HPND and bundled image-codec notices |
| yt-dlp | Video and format discovery | Unlicense for the Python wheel. See notices for upstream components. |
| gallery-dl | Image, gallery, and carousel discovery | GPL-2.0-only |
| Playwright and bundled Node.js | Isolated browser driver | Apache 2.0 and Node.js notices |
| Chrome for Testing Headless Shell 161.0.8219.4 | Isolated dynamic page rendering | Included Chromium and third-party notices |
| FFmpeg/ffprobe n8.1.4-54-gc9f829d653 | Local media inspection and stream-copy processing | Shared LGPL build with version 3 components enabled |
| PyInstaller bootloader | Onedir executable | GPL 2.0 with the PyInstaller distribution exception |

Dropcord's source uses the [Apache License 2.0](../LICENSE). The ZIP includes wheel metadata and license files in `THIRD_PARTY_NOTICES`. Dropcord bundles and imports gallery-dl, which is GPL-2.0-only. Review Apache 2.0 and GPLv2 compatibility and the corresponding-source requirements before distributing the combined Windows ZIP. [Apache Software Foundation on GPL compatibility](https://www.apache.org/licenses/GPL-compatibility.html), [gallery-dl upstream source](https://codeberg.org/mikf/gallery-dl), [PyInstaller license exception](https://pyinstaller.org/en/stable/license.html)

The FFmpeg archive ships separate DLLs and contains the upstream license list and build details. `ffmpeg.exe -version` reports the configuration and revision. The build script bundles the two needed executables and their DLLs; the upstream package's unrelated tools are unnecessary. Exact FFmpeg source revision `c9f829d653` and the versioned build recipe are linked below. Provide corresponding source, including applicable build scripts and dependency source, alongside any public binary offering. [FFmpeg source](https://github.com/FFmpeg/FFmpeg/tree/c9f829d653), [Versioned Windows build and source recipe](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/tag/autobuild-2026-12-30-12-43), [FFmpeg licensing](https://ffmpeg.org/legal.html)

Chromium comes from the pinned Chrome for Testing Headless Shell archive. The Windows package keeps the headless browser and Node.js driver and trims Playwright's developer UI, TypeScript declarations, and browser reinstall scripts. The package check runs JavaScript in the extracted browser. [Playwright browser packaging](https://playwright.dev/python/docs/browsers), [Chromium source](https://chromium.googlesource.com/chromium/src/+/refs/tags/161.0.8219.4)
