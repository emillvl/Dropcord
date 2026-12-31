from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

root = Path(SPECPATH).resolve().parent
inputs = root / ".build" / "inputs"
ffmpeg = next((inputs / "ffmpeg").glob("*/bin"))
chromium = inputs / "chromium" / "chrome-headless-shell-win64"
datas = [(str(file), "ffmpeg") for file in sorted(ffmpeg.iterdir()) if file.suffix.lower() == ".dll" or file.name in {"ffmpeg.exe", "ffprobe.exe"}]
datas += [(str(file), (Path("chromium") / file.relative_to(chromium).parent).as_posix()) for file in sorted(chromium.rglob("*")) if file.is_file()]
datas += collect_data_files("playwright", includes=["driver/**"])
datas += collect_data_files("certifi")
for package in ("yt-dlp", "gallery-dl", "playwright"):
    datas += copy_metadata(package)

hidden = ["anyio._backends._asyncio", "PIL.AvifImagePlugin"]
hidden += collect_submodules("yt_dlp.extractor")
hidden += collect_submodules("yt_dlp.networking")
hidden += collect_submodules("gallery_dl.extractor")

analysis = Analysis(
    [str(root / "src" / "dropcord" / "__main__.py")],
    pathex=[str(root / "src")],
    datas=sorted(set(datas)),
    hiddenimports=sorted(set(hidden)),
    excludes=["tkinter"],
)

# Strip developer assets after the Playwright hook collects the driver.
playwright_developer_files = (
    "playwright/driver/package/**/*.d.ts",
    "playwright/driver/package/bin/reinstall_*",
    "playwright/driver/package/bin/install_webkit_wsl.ps1",
    "playwright/driver/package/lib/vite/dashboard/**",
    "playwright/driver/package/lib/vite/htmlReport/**",
    "playwright/driver/package/lib/vite/recorder/**",
    "playwright/driver/package/lib/vite/traceViewer/**",
)
analysis.datas = [
    entry for entry in analysis.datas
    if not any(Path(entry[0]).full_match(pattern) for pattern in playwright_developer_files)
]

# FFmpeg and ffprobe load these DLLs beside their own executables. PyInstaller
# also adds the same inputs at the root during dependency discovery.
ffmpeg_library_copies = {
    (Path(destination).name, Path(source))
    for destination, source, _ in analysis.binaries
    if Path(destination).parent == Path("ffmpeg")
    and Path(source).parent == ffmpeg
    and Path(source).suffix.lower() == ".dll"
}
analysis.binaries = [
    (destination, source, type_code)
    for destination, source, type_code in analysis.binaries
    if (destination, Path(source)) not in ffmpeg_library_copies
]

pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="drop", console=True, upx=False)
release = COLLECT(exe, analysis.binaries, analysis.datas, name="drop", upx=False)
