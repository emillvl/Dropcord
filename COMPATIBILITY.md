# Source compatibility

Verification date **2026-12-30**. Controlled URLs are served by `tests/conftest.py` on an isolated loopback origin. These tests use generated images and video with silent AAC. The test harness explicitly permits its own origin. Production address policy blocks private and loopback resources.

| Source and URL category | Authorized material and expected result | Observed coverage |
| --- | --- | --- |
| Direct HTTP with opaque paths, redirects, Unicode and signed queries | Generated PNG and BMP. Save byte-for-byte with inferred file types. | Controlled Windows tests cover MIME mismatch, absent length, signed repeated parameters, 405 on HEAD, resume, restart, truncation and collisions. |
| Direct HTTPS media on NASA and MDN | NASA Apollo 11 photograph and MDN's example flower MP4. | Frozen delivery saved the 3,183,792-byte photograph and 1,128,375-byte MP4 using a system-only PATH. [NASA photo record](https://eol.jsc.nasa.gov/SearchPhotos/photo.pl?frame=5903&mission=AS11&roll=40), [MDN sample and asset repository](https://github.com/mdn/shared-assets) |
| Generic HTML without a dedicated provider | Generated original linked from an obscure publishing page, CC0 gallery and CC BY JSON-LD. Select primary media and preserve order. | Controlled tests cover explicit download signals, relative URLs, responsive image priority, malformed JSON, incidental assets, partial and mixed collections, ambiguity and disabled downloads. |
| Dynamic page | Authorized fixture creates a download link in JavaScript. | Verified with the isolated Chromium context on Windows outside the host's process sandbox. |
| PeerTube watch URL | Authorized public API fixture with an enabled progressive download. | Actual video saved with original bytes in the Windows suite. Live instance unverified. |
| Wikimedia Commons `File:` pages | Evan-Amos's CC0 Honeycrisp Apple photo. | Implements Commons `imageinfo` originals and license metadata. See [Windows acceptance](ACCEPTANCE.md) for the live result. [Source record](https://commons.wikimedia.org/wiki/File:Honeycrisp-Apple.jpg) |
| Openverse image record | Public image API with an explicit recognized license. | Live inspection got HTTP 403 for the previously tested CC0 record. File delivery was unverified. [Test record](https://openverse.org/image/9dd20162-ac3e-4442-ac1d-87014d785329) |
| Internet Archive item | CC0 map of the dolmens and megalithic sites around Béja. | Frozen item delivery saved the 63,604-byte JPEG original and reported its CC0 license. [Test record](https://archive.org/details/CarteDesDolmensEtHaouanetsDeBjaEtSesEnvirons.Tunisie) |
| Clear HLS and static DASH | Synthetic H.264 and silent AAC, plus fixtures with protection declarations. | Validates streams after lossless assembly. Live and encrypted layouts are outside support. |
| Mixed collections and extractor dispatch | Controlled gallery and Reel-shaped fixture. | Tests assert item order and byte identity. A controlled first-extractor miss falls through to the complementary path. |

## Provider page restrictions

| Provider | Status for page URLs |
| --- | --- |
| Instagram posts and Reels | Reels are video-only subjects. The separate authorized Reel `DhkZ1d3gVeS` returned a page without downloadable video in both builds. The originally reported Reel is live-untested. [Instagram Help](https://help.instagram.com/520831036611383/) |
| YouTube and Shorts | Playback extraction is excluded. YouTube's developer policies restrict downloading audiovisual content without prior written approval. [YouTube policies](https://developers.google.com/youtube/terms/developer-policies) |
| TikTok | The documented Display API covers authorized metadata and embeds. No verified page download integration. [TikTok Display API](https://developers.tiktok.com/docs/en/display-api-get-started/) |
| X, Reddit, Pinterest | Offered downloads and licensed resources can qualify through the generic path. Dedicated page and gallery support is unverified. [X video help](https://help.x.com/en/using-x/x-videos), [Pinterest downloads](https://help.pinterest.com/en-gb/article/download-an-image) |
| Facebook and Dailymotion | Dedicated download workflows are unverified. Generic discovery depends on source-provided permission. |
| Vimeo and Twitch | Their documented routes require suitable tokens or roles. Dropcord can consume an already-authorized direct link. Dedicated authenticated download APIs are unverified. [Vimeo download API](https://help.vimeo.com/hc/en-us/articles/12427806914577-About-video-file-download-links-from-the-API), [Twitch Clips](https://dev.twitch.tv/docs/api/reference/clips) |
| Tumblr and Flickr | No verified dedicated page or album integration. Explicit page download signals and the supplied file URL can qualify. [Flickr API](https://www.flickrhelp.com/hc/en-us/articles/4404070036884-Flickr-API) |

This matrix describes the tested authorization and URL paths. Hostname or extractor recognition alone does not establish compatibility.
