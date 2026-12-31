import asyncio
import json
import os
import subprocess
import warnings
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .errors import DropError, Exit
from .model import Kind, Protocol, integer, number, text
from .resources import require_component

_IMAGE_EXT = {
    "JPEG": "jpg",
    "PNG": "png",
    "GIF": "gif",
    "WEBP": "webp",
    "AVIF": "avif",
    "BMP": "bmp",
    "TIFF": "tiff",
    "ICO": "ico",
    "JPEG2000": "jp2",
}
_VIDEO = {"mp4", "mov", "mkv", "webm", "avi", "mpeg", "ts", "ogv", "flv", "3gp", "asf"}
_AUDIO = {"mp3", "wav", "flac", "aac", "ogg", "m4a", "opus", "aiff", "wma"}
_IMAGE = set(_IMAGE_EXT.values()) | {"jpeg", "apng", "heif", "heic", "tif"}
_MIME = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/apng": "apng",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
    "image/heic": "heic",
    "image/heif": "heif",
    "image/bmp": "bmp",
    "image/tiff": "tiff",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
    "video/x-matroska": "mkv",
    "video/x-msvideo": "avi",
    "video/mpeg": "mpeg",
    "video/mp2t": "ts",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/flac": "flac",
    "audio/ogg": "ogg",
    "audio/aac": "aac",
    "audio/mp4": "m4a",
    "audio/opus": "opus",
    "application/ogg": "ogg",
}


@dataclass(frozen=True, slots=True)
class Media:
    kind: Kind
    extension: str
    width: int | None = None
    height: int | None = None
    duration: float | None = None
    video_codec: str = ""
    audio_codec: str = ""


def kind_of(extension: str) -> Kind:
    extension = extension.lower().lstrip(".")
    if extension in {"gif", "apng"}:
        return Kind.ANIMATION
    if extension in _IMAGE:
        return Kind.IMAGE
    if extension in _VIDEO:
        return Kind.VIDEO
    if extension in _AUDIO:
        return Kind.AUDIO
    return Kind.UNKNOWN


def hint(url_path: str, mime: str = "") -> tuple[Protocol, Media | None]:
    suffix = url_path.rsplit("/", 1)[-1].rpartition(".")[2].lower()
    mime = mime.partition(";")[0].lower()
    if (
        mime
        in {
            "application/vnd.apple.mpegurl",
            "application/x-mpegurl",
            "audio/mpegurl",
            "audio/x-mpegurl",
        }
        or suffix == "m3u8"
    ):
        return Protocol.HLS, None
    if mime == "application/dash+xml" or suffix == "mpd":
        return Protocol.DASH, None
    extension = _MIME.get(mime, suffix)
    kind = kind_of(extension)
    return Protocol.FILE, Media(kind, extension) if kind is not Kind.UNKNOWN else None


def signature(data: bytes) -> Media | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR" and len(data) >= 24:
        return Media(
            Kind.IMAGE,
            "png",
            int.from_bytes(data[16:20], "big"),
            int.from_bytes(data[20:24], "big"),
        )
    if data.startswith((b"GIF87a", b"GIF89a")) and len(data) >= 10:
        return Media(
            Kind.ANIMATION,
            "gif",
            int.from_bytes(data[6:8], "little"),
            int.from_bytes(data[8:10], "little"),
        )
    if data.startswith(b"\xff\xd8\xff"):
        return Media(Kind.IMAGE, "jpg")
    if (
        data[:2] == b"BM"
        and len(data) >= 26
        and data[14:18] in (b"\x0c\0\0\0", b"\x28\0\0\0", b"\x6c\0\0\0", b"\x7c\0\0\0")
    ):
        return Media(Kind.IMAGE, "bmp")
    if data.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")):
        return Media(Kind.IMAGE, "tiff")
    if data.startswith(b"RIFF"):
        match data[8:12]:
            case b"WEBP":
                return Media(Kind.IMAGE, "webp")
            case b"AVI ":
                return Media(Kind.VIDEO, "avi")
            case b"WAVE":
                return Media(Kind.AUDIO, "wav")
    if data.startswith(b"RF64") and data[8:12] == b"WAVE":
        return Media(Kind.AUDIO, "wav")
    if data[4:8] == b"ftyp" and len(data) >= 12:
        brand = data[8:12]
        if brand in {b"avif", b"avis"}:
            return Media(Kind.IMAGE, "avif")
        if brand in {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"}:
            return Media(Kind.IMAGE, "heic")
        if brand == b"qt  ":
            return Media(Kind.VIDEO, "mov")
        if brand in {b"M4A ", b"M4B "}:
            return Media(Kind.AUDIO, "m4a")
        return Media(Kind.VIDEO, "3gp" if brand.startswith(b"3gp") else "mp4")
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return Media(Kind.VIDEO, "webm" if b"webm" in data[:512] else "mkv")
    if data.startswith(b"OggS"):
        if b"OpusHead" in data[:4096]:
            return Media(Kind.AUDIO, "opus")
        if b"theora" in data[:4096]:
            return Media(Kind.VIDEO, "ogv")
        return Media(Kind.AUDIO, "ogg")
    if data.startswith(b"fLaC"):
        return Media(Kind.AUDIO, "flac")
    if data.startswith(b"ID3"):
        return Media(Kind.AUDIO, "mp3")
    if len(data) >= 4 and data[0] == 0xFF:
        if data[1] & 0xF6 == 0xF0:
            return Media(Kind.AUDIO, "aac")
        if data[1] & 0xE0 == 0xE0 and data[1] & 0x06 and data[2] & 0xF0 not in {0, 0xF0}:
            return Media(Kind.AUDIO, "mp3")
    if data.startswith((b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3")):
        return Media(Kind.VIDEO, "mpeg")
    if len(data) > 376 and data[0] == data[188] == data[376] == 0x47:
        return Media(Kind.VIDEO, "ts")
    if data.startswith(b"FLV\x01"):
        return Media(Kind.VIDEO, "flv")
    if data.startswith(b"FORM") and data[8:12] in {b"AIFF", b"AIFC"}:
        return Media(Kind.AUDIO, "aiff")
    if data.startswith(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c"):
        return Media(Kind.VIDEO, "asf")
    if data.startswith(b"\x00\x00\x01\x00"):
        return Media(Kind.IMAGE, "ico")
    if data.startswith(b"\x00\x00\x00\x0cjP  \r\n\x87\n"):
        return Media(Kind.IMAGE, "jp2")
    return None


def _image(path: Path) -> Media:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                extension = _IMAGE_EXT[image.format or ""]
                image.verify()
            with Image.open(path) as image:
                total = 0
                frames = getattr(image, "n_frames", 1)
                if frames > 3000:
                    raise ValueError("frame limit")
                for position in range(frames):
                    image.seek(position)
                    total += image.width * image.height
                    if total > 240_000_000:
                        raise ValueError("decoded pixel limit")
                    image.load()
                if frames > 1 and extension == "png":
                    extension = "apng"
                return Media(Kind.ANIMATION if frames > 1 else Kind.IMAGE, extension, *image.size)
    except (
        KeyError,
        OSError,
        ValueError,
        EOFError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as error:
        raise DropError(Exit.INVALID_MEDIA, "Dropcord couldn't read the complete image.") from error


async def tool(name: str, *args: str, timeout: float = 45, cwd: Path | None = None) -> bytes:
    executable = require_component("ffmpeg", name + ".exe")
    process = await asyncio.create_subprocess_exec(
        str(executable),
        *args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=cwd or executable.parent,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    try:
        async with asyncio.timeout(timeout):
            stdout = process.stdout
            assert stdout is not None
            output = bytearray()
            while block := await stdout.read(65536):
                output.extend(block)
                if len(output) > 2 * 1024 * 1024:
                    raise DropError(
                        Exit.PROCESSING,
                        f"{name} returned more diagnostic data than Dropcord can read.",
                    )
            if await process.wait():
                raise DropError(Exit.PROCESSING, f"{name} couldn't process the media.")
            return bytes(output)
    except TimeoutError as error:
        raise DropError(Exit.PROCESSING, f"{name} timed out while processing the media.") from error
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


async def validate(path: Path, expected: Kind = Kind.UNKNOWN) -> Media:
    with path.open("rb") as file:
        guess = signature(file.read(8192))
    if not guess:
        raise DropError(Exit.INVALID_MEDIA, "The response didn't contain a supported media file.")
    if guess.kind in {Kind.IMAGE, Kind.ANIMATION} and guess.extension != "heic":
        result = await asyncio.to_thread(_image, path)
    else:
        result = await _inspect_av(path, guess)
    images = {Kind.IMAGE, Kind.ANIMATION}
    if (
        expected is not Kind.UNKNOWN
        and expected != result.kind
        and not ({expected, result.kind} <= images)
    ):
        raise DropError(
            Exit.INVALID_MEDIA,
            f"Expected {expected} media. The server sent {result.kind} media.",
        )
    return result


async def _inspect_av(path: Path, guess: Media) -> Media:
    try:
        info = json.loads(
            await tool(
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-show_entries",
                "format=duration:stream=codec_name,codec_type,width,height:stream_disposition=attached_pic",
                "-of",
                "json",
                "-i",
                str(path),
            )
        )
        video: dict = next(
            (
                s
                for s in info["streams"]
                if s.get("codec_type") == "video"
                and not s.get("disposition", {}).get("attached_pic")
            ),
            {},
        )
        audio: dict = next((s for s in info["streams"] if s.get("codec_type") == "audio"), {})
        if not (video or audio):
            raise ValueError("no streams")
        if guess.kind is Kind.IMAGE and not video:
            raise ValueError("no image")
        # Decode a short sample of the primary video and audio.
        await tool(
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-i",
            str(path),
            "-t",
            "1",
            "-map",
            "0:V:0?",
            "-map",
            "0:a:0?",
            "-f",
            "null",
            "-",
        )
    except (DropError, ValueError, KeyError, TypeError) as error:
        if isinstance(error, DropError) and error.code is Exit.DEPENDENCY:
            raise
        raise DropError(
            Exit.INVALID_MEDIA,
            "Dropcord couldn't read the file format or its main audio and video tracks.",
        ) from error
    kind = guess.kind if guess.kind is Kind.IMAGE else Kind.VIDEO if video else Kind.AUDIO
    extension = guess.extension
    if extension == "mp4" and not video:
        extension = "m4a"
    if extension == "asf" and not video:
        extension = "wma"
    return Media(
        kind,
        extension,
        integer(video.get("width")),
        integer(video.get("height")),
        number(info.get("format", {}).get("duration")),
        text(video.get("codec_name")),
        text(audio.get("codec_name")),
    )
