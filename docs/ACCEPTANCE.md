# Windows acceptance

## Dropcord 0.4.1

The Windows x64 release was tested on 2026-12-31 under a standard Windows user account. The launcher and executable ran from a portable folder with spaces and Unicode characters and a system-only PATH. The executable SHA-256 is `cf66082eb99ebb21255fa4cf3e78a566f615fefd47d211e8380b644220503a50`. All 103 automated tests, Ruff, and mypy passed.

| Check | Result |
| --- | --- |
| Terminal and launcher | The interactive console used the requested help colors and showed processing on a new line after a live download reached 100%. With redirected streams, the command output was plain. The launcher stayed idle with a URL on the clipboard and reported usage for incomplete commands. |
| Default and custom saves | A NASA JPEG went to Pictures and the MDN sample MP4 went to Videos. The JPEG saved to a custom Unicode path matched the default save. A Unicode YouTube filename saved intact. |
| Windows clipboard | After process exit, one NASA still and one Pinterest still each exposed a file and a native image format. The NASA carousel exposed two original files in source order. Cleanup kept the files referenced by the active clipboard. Video `--copy` returned exit 10 with `Can't copy videos to the clipboard.` |
| YouTube and X | The authorized YouTube speech sample saved as 1920 × 1080 VP9 with AAC at 322.455 s. X saved NASA's 800 × 800 JPEG and a 1280 × 720 H.264 video with AAC at 164.885 s. |
| Instagram | The authorized Reel saved as 1080 × 1920 VP9 with AAC at 50.089 s. A NASA still saved at 1440 × 1440, and both 1080 × 1350 carousel JPEGs matched the original hashes in source order. |
| Pinterest | The short and full URLs saved the same 714 × 736 JPEG. The original 160 × 350 GIF retained all 42 frames. Two reported video pins resolved to HLS with AAC. Video file delivery remains unverified because audio provenance and download permission could not be confirmed. |
| Direct links and page discovery | Direct NASA and MDN files saved. Flickr's Project Apollo Archive page returned an original 1022 × 1024 JPEG through generic page discovery. Internet Archive delivered the CC0 map. |
| Access errors | Reddit and Vimeo samples reported human verification. Wikimedia Commons returned HTTP 429 on the CC0 image and its retry. The fixture suite verified distinct sign-in, restriction, expiry, rate-limit, and network errors. |

The package removes seven duplicate FFmpeg DLLs, saving about 164 MiB in the extracted runtime. Both packaged media tools started with their DLLs beside them, and the live merge tests used those tools. The release builder checks the ZIP inventory and CRC, extracts it to a new location, runs JavaScript in its bundled headless browser, and runs the bundled executable and launcher with a system-only PATH.

## Instagram posts and Pinterest share links

On 2026-12-31, the root launcher loaded the verified Windows x64 runtime with a system-only PATH. Its executable SHA-256 is `6460097599276d35c0fe8d76dedb7463ccc142771c8fc9f0aa893d52ec2ac6f2`. The module inventory includes both extractors for Instagram and Pinterest. All 101 automated tests, Ruff and mypy passed.

| Sample | Saved file verification | Native clipboard verification |
| --- | --- | --- |
| NASA Instagram still | One original 1440 × 1440 JPEG, 409,270 bytes. | |
| NASA Instagram carousel | Two original 1080 × 1350 JPEGs in source order, 457,085 and 437,985 bytes. Both hashes matched the independent source check. | After Dropcord exited, one CF_HDROP list contained both files in source order. The hashes matched the saved files. |
| Download-eligible Pinterest image | The short and full URLs saved the same original 714 × 736 JPEG, 74,560 bytes. The hash matched standalone gallery-dl. | After Dropcord exited, CF_HDROP held one matching file and CF_DIBV5 was available to image applications. |
| Download-eligible Pinterest GIF | The executable saved the original 160 × 350 GIF, 1,837,059 bytes. All 42 frames decoded and the hash matched standalone gallery-dl. | |
| Authorized Instagram Reel | FFprobe verified VP9 at 1080 × 1920, AAC and 50.089 s. The same media was also saved through its `/p/` URL. | Video `--copy` returned exit 10 with `Can't copy videos to the clipboard.` The previous image remained on the clipboard. |

Each reported Instagram carousel resolved to three stills during metadata inspection. The second reported Pinterest link resolved to HLS with an AAC rendition. The underlying extractor errors, the full-length pin comparison and the remaining file coverage are recorded in the [source compatibility results](COMPATIBILITY.md).

## Targeted retrieval test build

On 2026-12-31, an offline freeze supplied a local Windows x64 test build. The Windows launcher ran from a relocated folder with spaces and Unicode characters using a system-only PATH. The YouTube sample was saved through standalone yt-dlp, Python Dropcord, the frozen executable and the launcher. `ffprobe` verified 1080p VP9 and AAC in each output. The portable build also validated a Reddit CDN image, the X photos and video, a Pinterest image, the Instagram Reel, the direct MDN MP4, and the Project Apollo Archive photo from generic page discovery. The Reddit post and Vimeo samples returned verification challenges in the executable and launcher. [Detailed source-by-source results](COMPATIBILITY.md)

Default image delivery wrote a validated original to the Windows Pictures Known Folder. YouTube video `--copy` returned exit 10 with `Can't copy videos to the clipboard.` All 98 automated tests, Ruff, and mypy passed. The native post-exit image clipboard results below are from the 0.4.0 baseline.

## Dropcord 0.4.0 baseline

The Python migration was developed on Windows x64, NT build 26300. The baseline command `where.exe drop` resolved to the installed per-user `Programs\Dropcord\bin\drop.exe`, SHA-256 `eec976e4b528c2207e4ac21d01efb94e4720ffd52e621af5fa0a88ddeb847c6d`. That executable identified itself as Dropcord 0.2.1. The initial Git tip `186b53c` also declared 0.2.1. Its resolver mapped an empty set of permitted page candidates to an authorization error. The evaluator cannot establish that this code path caused the reported 0.3.0 result without that build or a permitted live reproduction.

## Reported Reel

The literal command argument and its complete Markdown wrapper preserve the reported Reel's query, ampersand, and trailing equals signs. The result was verified through `cmd.exe` with delayed expansion disabled. The scoped resolver treats a Reel as one video, so a poster cannot pass. The synthetic owned-video test inspects actual video and silent AAC output. A controlled first-extractor miss falls through to a later resolver.

The originally reported Reel `Dg5d-BBIU0x` was tested for argument handling only. Its live outcome is untested and the original failure remains unresolved.

The developer authorized a separate Reel, `DhkZ1d3gVeS`. A source run with the literal link and a frozen run with its Markdown wrapper both returned HTTP 200 HTML, zero downloadable video candidates, and exit `3`. Redacted inspection found zero media tags, zero download links, and no declared downloadable video. Separate metadata-only checks using the authorized URL returned HTTP 400 through yt-dlp and HTTP 401 through gallery-dl. There was no media payload or audio track to validate. This is an observed live retrieval failure on the separate authorized Reel.

## Verification

The release executable SHA-256 is `bebf733dffa20678dff6651de92aac606f8a4cdc2d3bb3176822607a8722cef0`. Two independent clean Windows freezes matched across all 542 bundled files. The package's `RELEASE.json` records the executable hash and pinned native inputs. The ZIP has a companion SHA-256 file, and `SHA256SUMS` covers its staged files. The build checks the archive inventory, extracts it, and runs its launcher and direct executable with a system-only PATH. All 77 automated tests, Ruff, and mypy passed.

| Command or scenario | Expected result | Observed result |
| --- | --- | --- |
| `drop "https://images-assets.nasa.gov/image/as11-40-5903/as11-40-5903~orig.jpg" --out <folder>` | Validate and save the authorized original photograph | Frozen delivery saved the 3,183,792-byte JPEG. [NASA photo record](https://eol.jsc.nasa.gov/SearchPhotos/photo.pl?frame=5903&mission=AS11&roll=40) |
| `drop "https://mdn.github.io/shared-assets/videos/flower.mp4" --out <folder>` | Validate and save the permitted MP4 | Frozen delivery saved 1,128,375 bytes. |
| `drop "https://commons.wikimedia.org/wiki/File:Honeycrisp-Apple.jpg" --info` | Inspect original file metadata with no file delivery | Commons returned the original JPEG dimensions, length and CC0 attribution. The image CDN separately returned HTTP 429. |
| `drop "https://archive.org/details/CarteDesDolmensEtHaouanetsDeBjaEtSesEnvirons.Tunisie" --out <folder>` | Use the item’s authorized original media | Frozen delivery saved the 63,604-byte JPEG and reported CC0. |
| Loopback fixture with a >2 GiB WAV | Save and validate the complete generated PCM file | Source delivery saved 2,148,532,268 bytes. Full SHA-256 matched. |
| Ctrl+C during an active transfer in an isolated Windows console | Exit 130 and leave the destination empty | Observed exit 130, no final file or staged part. Signal-to-exit measurement included harness overhead. |

## Native save and clipboard

The frozen release was tested on the interactive Windows desktop from a relocated directory containing spaces, Turkish characters, and CJK characters. The test used NASA's 1280 × 1249 JPEG and MDN's flower MP4. It restored the previously copied text after testing.

| Command or desktop check | Expected result | Observed result |
| --- | --- | --- |
| Start the launcher with a different URL on the clipboard. Run `drop`, `drop --copy`, and `drop --help`. | The launcher stays ready. Incomplete invocations report usage. The preloaded URL stays on the clipboard. | Passed. The session stayed idle, both incomplete forms reported usage, and the clipboard text matched the preloaded fixture. |
| `drop "<NASA image>" --info` and `drop "<NASA image>"` | Inspection leaves the clipboard unchanged. Saving writes the image to Pictures. | Passed. Pictures received the JPEG and its SHA-256 matched the custom output and clipboard backing file. |
| `drop "<MDN video>"` | Save a validated video to Videos. | Passed. The MP4 SHA-256 was `0cd83d944a6ca7822b4a8306cecc60a36e859b041f6702c6a1ad9ead78924451`. |
| `drop "<MDN video>" --copy` | Report the video-copy restriction and preserve the clipboard and destination directory. | Exit `10`, with `Can't copy videos to the clipboard.` The clipboard text and Videos directory listing were unchanged. |
| `drop "<NASA image>" --copy` | Publish the original file and a native image without a new Pictures copy. | Passed. `CF_HDROP` and `CF_DIBV5` were available after exit. The original and backing file SHA-256 was `24bf4ce093822101801f5ba3cad3f84525a5c6a42927b0a29579581c13c691ce`. This invocation took 0.827 s including retrieval. |
| Ctrl+V in Paint after Dropcord had exited | Paste the downloaded bitmap. | The 1280 × 1249 image appeared as a selection in Paint. |
| Failed `--copy`, followed by `--clean` with the clipboard held open and then available | Preserve the prior clipboard on failure and keep its active backing file. | Passed. The failed request left the seeded text unchanged. Both cleanup attempts retained the currently referenced JPEG. |

File Explorer Ctrl+V remains unverified. To repeat that check, copy the permitted NASA JPEG with `--copy`, close the Dropcord launcher, and press Ctrl+V in an empty File Explorer folder. Compare the pasted file's SHA-256 with the value above. The Explorer window could not be obtained for the scripted desktop check. Exact crash timing at every publication and cleanup step remains unverified. Video pasting was replaced by the save and rejection checks above.
