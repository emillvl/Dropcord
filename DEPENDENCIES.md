# Build and dependency notices

The portable Release ZIP contains the x64 Dropcord executable, documentation, and redistribution notices. The MSVC C and C++ runtimes used by Dropcord are linked statically. Windows supplies Schannel, Winsock, Known Folder and clipboard APIs, Windows Imaging Component, and XmlLite.

| Component | Version | Use | License or distribution |
| --- | --- | --- | --- |
| libcurl | 8.24.0 | HTTP, HTTPS, URL parsing, and socket reuse. Built statically with Schannel. | curl license. See licenses/curl.txt. |
| Lexbor | 3.0.0 | Parse HTML without executing JavaScript. Built statically. | Apache License 2.0 and upstream notice. See licenses/lexbor.txt and licenses/lexbor-notice.txt. |
| JSON for Modern C++ | 3.12.0 | Bounded source metadata parsing. | MIT. See licenses/nlohmann-json.txt. |
| Microsoft Windows APIs | Windows SDK 10.0.26100.0 at build time | TLS provider, file I/O, clipboard, image decoding, XML, process control, and platform folders. | Windows system components. |
| FFmpeg and FFprobe | 8.0.1 used for testing | Generate silent fixtures, verify codec preservation, and optionally stream-copy split tracks. | The optional executable comes from a separate distribution. FFmpeg licensing varies by enabled components. [FFmpeg license documentation](https://ffmpeg.org/legal.html) |

CMake, MSVC, Git, PowerShell 7, and Node.js are developer tools. FFmpeg is optional and supplied separately for operations requiring remuxing. A packaged Dropcord invocation requires only drop.exe and Windows system libraries for direct retrieval, webpage resolution, clipboard delivery, and compatible single-track assembly.

## Rebuilding

Use the dependencies declared in [Dependencies.cmake](cmake/Dependencies.cmake). CMake verifies the SHA-256 before extraction. For an offline dependency cache, put the exact archives at .tools/sources with the filenames declared in that file. The archives are source inputs and can be kept separate from the checkout.

The Release link uses deterministic timestamp generation. The packaging script sets ZIP entry timestamps to a stable value and writes a companion SHA-256. The x64 builds recorded in [Acceptance](ACCEPTANCE.md) used the same compiler, SDK, and pinned dependency archives.
