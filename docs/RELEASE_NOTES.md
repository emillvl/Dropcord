# Dropcord 0.4.1

- Reworked the Windows help, progress, and errors. The help uses color in supported terminals. Redirected output is plain text. Download progress finishes its line before processing or save messages appear.
- Instagram posts use their public photo records for original images and carousel order. Pinterest short links keep the public lookup context through redirects. Download-eligible stills and GIFs were verified in the portable build.
- Shipped one copy of each bundled FFmpeg library beside the media tools and trimmed Playwright's unused developer assets. The ZIP includes Python, the extractors, FFmpeg, the browser runtime, dependency notices, and file checksums.
- Verified default and custom saves, native clipboard files after exit, clipboard protection during cleanup, Unicode paths, and the portable launcher from a relocated package.
- Dropcord reports confirmed sign-in requirements and site restrictions. Retrieval runs without personal browser session access. Carousel item selection is deferred.

See the [Windows acceptance record](ACCEPTANCE.md) and [platform compatibility](COMPATIBILITY.md) for live results and remaining limits.
