# Windows acceptance

## 0.2.1

All four Windows CTest entries passed. The native console accepted a pasted URL with an ampersand and the redirected-input test preserved a signed query string. Direct X, Reddit, and Pinterest image URLs saved successfully. The reported X post and Instagram Reel returned HTML responses with no authorized download found by the resolver.

## 0.2.0

The Windows suite passed all four CTest entries. The CLI tests checked help with no arguments and an explicit URL requirement for --copy. The reported X post produced the X authorization error. A direct X CDN URL delivered the 106,969-byte public-domain NASA JPEG.

The per-user installation was added to the user Path and verified from outside the repository in PowerShell and Command Prompt. The Dropcord Terminal shortcut opened a prompt with usage visible. The two MSVC Release builds matched at SHA-256 c65710e22d19b891a6a159fd967f9638f4587832a7ff7931ce51dfa106ebf0e4.

## 0.1.0 baseline

**2026-12-30** on the developer’s Windows 11 26H2 x64 PC, build 26300. Tests used synthetic PNG, BMP, and silent MP4 fixtures on a loopback HTTP server. Live source tests are recorded in [Source compatibility](COMPATIBILITY.md).

| Check | Observed result |
| --- | --- |
| Default save | drop saved the PNG to Pictures/Dropcord, the silent MP4 to Videos/Dropcord, and the silent PCM WAV to Music/Dropcord. SHA-256 checks verified original bytes. The PNG also matched the copy delivered to the clipboard. |
| Clipboard-only delivery | Dropcord provided the real PNG file after the process exited. The Pictures gallery count stayed constant during clipboard delivery. |
| Actual Explorer Ctrl+V | The Windows clipboard file pasted into an empty Explorer tab as Çiçek.png. The pasted file existed on disk and was hashed. |
| Actual Paint Ctrl+V | The native image pasted into a blank Paint canvas as a 64 × 48 selection. A separate Win32 CF_DIBV5 read confirmed the original alpha byte and bitmap dimensions after process exit. |
| Actual Discord Ctrl+V | A silent H.264 MP4 pasted into an empty draft as an attachment. The draft attachment was cleared before any send. |
| Clipboard reliability | A failed retrieval and a clipboard held by a separate native thread preserved the clipboard sequence number. A two-file copy retained both a Unicode PNG filename and the MP4 file. |
| Cache cleanup | With the lease timestamp advanced past expiry, --clean retained a referenced batch and deleted an unreferenced batch. |
| Ctrl+C | An isolated Windows console delivered Ctrl+C during a partial transfer. Dropcord exited with 130 and left the destination empty. |
| HTTP and media integration | Tests covered unchanged file bytes, redirects, MIME mismatch, missing length, corrupt media, collisions, timeout, rate limiting, disk-space rejection, resume, concurrency, and stale part cleanup. |
| Stream quality and protection | FFprobe reported the original H.264 dimensions for output from HLS and DASH, and AAC for the combined split-track output. Protected HLS and DASH fixtures caused no key or segment requests. |
| Portable and installed Release | The ZIP checksum and extracted executable were verified. The extracted binary started and retrieved media with a system-only PATH. The installed executable started in the per-user Programs/Dropcord/0.1.0 directory. PE imports listed only Windows system DLLs. |
| Independent build | The primary and separate MSVC static-analysis Release builds had identical executable SHA-256 values. The final analysis build reported no compiler or analyzer warnings. |

The executable SHA-256 for these builds was 32d75df10709dc94daf82bae7df6ba6f356e8c5d2eb077fcf5f93262e3e01420.

See [Performance](PERFORMANCE.md) for the measured cancellation and clipboard timings.
