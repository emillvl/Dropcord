# Dropcord 0.4.0

- The Windows x64 ZIP bundles a Python runtime, both extractor libraries, media inspection tools, and headless Chromium. Start it with `Dropcord.cmd` or run `bin\drop.exe` directly.
- Retrieval uses one explicit URL argument. The same terminal can run save, clipboard, custom-directory, info, cleanup, and help commands independently.
- Default saves use the Windows Known Folder itself. The clipboard provides real files and a native image format for eligible still images. Video uses the save commands. SQLite tracks clipboard backing files and their retention.
- Direct streaming supports safe redirects, strong-ETag resume, signature validation and collision-safe delivery. Clear finite streams are assembled with the original codecs where supported.
- Authorized webpage discovery supports dedicated APIs, structured metadata, explicit links, relevant embeds, and isolated rendering. See [Source compatibility](COMPATIBILITY.md) for coverage and limits.
- The reported Instagram Reel is covered by literal and Markdown argument regression tests. See [Windows acceptance](ACCEPTANCE.md) for what remains unresolved.
