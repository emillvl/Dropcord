# Source compatibility

Verification date **2026-12-30**. Controlled tests use generated images and silent video and can be repeated with the repository fixtures. Live providers may change their responses or impose additional limits.

| Source and URL path | Authorized test material | Observed result | Limits |
| --- | --- | --- | --- |
| Direct HTTP, including opaque paths, query strings and redirects | Generated PNG and BMP on a loopback fixture | Exact bytes saved, opaque and incorrect MIME responses recognized by signature, Unicode filenames retained, length and resume behavior checked | HTTP and HTTPS. Supported file signatures and available server permissions are required. |
| X direct media URL | NASA’s public-domain John Glenn photo served by X’s media CDN. [Image record](https://commons.wikimedia.org/wiki/File:John_Glenn_at_the_Cape_in_1962.jpg) | Direct JPEG delivery tested in 0.2.0. | X post URLs require an offered download. A playback preview does not grant download access. |
| Reddit direct file | Public-domain 1945 Korea administrative map, attributed to the CIA. [Image record](https://commons.wikimedia.org/wiki/File:1945_Korea_Administrative_Divisions_(30252754834).jpg) | Direct JPEG delivery from i.redd.it tested in 0.2.1. | A Reddit post page can have different access and download rules from the file URL. |
| Pinterest direct file | Public-domain Raffaello Sernesi painting. [Image record](https://commons.wikimedia.org/wiki/File:Sernesi_Romito.jpg) | Direct JPEG delivery from i.pinimg.com tested in 0.2.1. | The test verified the file URL. |
| Generic HTML on an unrecognized host | Fixture gallery with a CC0 declaration, a separate publishing page with an original download, and a CC BY JSON-LD media record | Highest responsive image selected, two items retrieved with --all, metadata and credit printed, logo skipped | HTML and structured metadata. A download signal or recognized license is required. |
| Openverse image pages | Topher’s CC0 image of a wooden produce sign. [Record](https://openverse.org/image/9dd20162-ac3e-4442-ac1d-87014d785329) | Live API resolved the image and Dropcord saved the JPEG from its provider | Single image records. The linked provider must serve the file. |
| Internet Archive item pages | CC0 map of dolmens and haouanets in Béja. [Record](https://archive.org/details/CarteDesDolmensEtHaouanetsDeBjaEtSesEnvirons.Tunisie) | Live API listed the 62.1 KiB JPEG original and Dropcord saved it | Supported originals from items with a recognized open license. Restricted entries are excluded. |
| Wikimedia Commons File pages | Evan-Amos’s CC0 Honeycrisp Apple image. [Record](https://commons.wikimedia.org/wiki/File:Honeycrisp-Apple.jpg) | Live metadata returned the 2880 × 2600 JPEG, 3.0 MiB size, license and creator. File requests returned HTTP 429. | The resolver uses the original file URL. Delivery from the live file server was rate limited during verification. |
| PeerTube watch links | Controlled API document and synthetic silent MP4 | Watch-link metadata and progressive-file delivery passed. A disabled download was refused. | Verified with the fixture. Public or unlisted finite videos must advertise a progressive download and enable downloads. |
| HLS playlists | Silent H.264 in MPEG-TS and fragmented MP4 | Both layouts saved with the original codec and dimensions. An encrypted declaration produced an authorization error before requesting keys or segments. | Finite playlists and compatible variants. Discontinuities and encrypted streams are excluded. |
| DASH manifests | Synthetic static MPD with H.264 and a separate MPD with H.264 plus silent AAC | Static assembly and optional FFmpeg stream-copy mux passed. ContentProtection was refused before requesting the media. | Single static period and supported segment layouts. Split tracks require FFmpeg. |

## Platform post pages

| Platform | Scope |
| --- | --- |
| YouTube and Shorts | The official API requires prior written approval for audiovisual downloads. Watch pages and playback streams are unsupported. [YouTube developer policies](https://developers.google.com/youtube/terms/developer-policies/) |
| Instagram posts and Reels, Facebook | Dropcord checks disclosures in the public HTML response. The reported Instagram Reel returned a page with no authorized download. |
| TikTok | Page downloading is unsupported. TikTok’s Display API is documented for authorized metadata and embeds. [TikTok Display API](https://developers.tiktok.com/doc/display-api-get-started/) |
| X posts | Dropcord checks the public webpage for an offered file. X’s post and embed responses for the reported case contained no download link. Video download availability depends on the uploader and X’s controls. [X Help](https://help.x.com/en/using-x/x-videos) |
| Reddit | No verified post, gallery, or playback integration. |
| Pinterest pins and collections | Public pages are checked for offered files. Pinterest documents image downloads and limits on video Pins. [Pinterest Help](https://help.pinterest.com/en-gb/article/download-an-image) |
| Vimeo | No verified page integration. Vimeo’s documented download links require a suitable API token and permissions. [Vimeo Help](https://help.vimeo.com/hc/en-us/articles/12427806914577-About-video-file-download-links-from-the-API) |
| Twitch | No verified channel, VOD, or clip resolver. Its official clip download API requires broadcaster or authorized editor access. [Twitch Clips API](https://dev.twitch.tv/docs/api/reference/clips) |
| Dailymotion | No verified page integration. |
| Tumblr | Generic discovery can inspect public HTML when an authorized download is explicit. Dedicated post or album support is unverified. |
| Flickr | No verified Flickr photo page integration. Flickr’s API has a key and original-file access rules. [Flickr API](https://www.flickrhelp.com/hc/en-us/articles/4404070036884-Flickr-API) |

The generic resolver operates on standards and download signals, so a page can qualify without a domain-specific resolver. Playback and preview metadata qualify only with a separate download signal or recognized license.
