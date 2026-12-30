# Dropcord release notes

## 0.2.1

- Pass a hyphen in place of a URL to read a pasted line or standard input. Ampersands in a pasted URL reach Dropcord as part of the link.
- Check recognized platform pages for explicitly offered files or media-specific licenses. Direct Reddit and Pinterest image URLs were verified alongside X media URLs.

## 0.2.0

- Run drop with no arguments for help. All retrieval commands take the source URL on the command line. The explicit --copy option continues to copy the retrieved file.
- Check X links for offered downloads and give a source-specific error when an X post supplies no file. Direct X media URLs use ordinary HTTP retrieval.

## 0.1.0

- Windows x64 CLI with direct retrieval, download-aware webpage discovery, and public API resolvers for Wikimedia Commons, Openverse, Internet Archive, and qualifying PeerTube watch links.
- Known Folder and custom-folder delivery with Windows-safe filenames, collision handling, streamed writes, and media validation.
- CF_HDROP for files and CF_DIBV5 for compatible still images, with temporary clipboard storage and active-reference protection during cleanup.
- Metadata inspection, collection delivery, bounded concurrent transfers, safe redirects, Ctrl+C cancellation, and in-invocation resume with a strong ETag.
- Finite clear HLS and static DASH assembly. Separate compatible audio and video can be stream-copied with an independently supplied FFmpeg executable.

See the [compatibility matrix](COMPATIBILITY.md) for observed live and controlled results and the platform-page limits.
