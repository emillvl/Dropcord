import asyncio
import io
import itertools
import logging
import multiprocessing
import os
from collections.abc import Mapping
from contextlib import redirect_stderr, redirect_stdout, suppress
from dataclasses import replace
from multiprocessing.connection import Connection
from urllib.parse import urlsplit

from .discovery import Page, candidate
from .errors import DropError, Exit
from .media import signature
from .model import Candidate, Item, Kind, Protocol, Resolution, integer, number, text
from .network import PROBE, Http, media_type, raw_stream, read_small
from .sources import form, host_of, under


class _Silent(io.TextIOBase):
    def write(self, value):
        return len(value)

    def debug(self, *args):
        pass

    warning = error = debug


async def _metadata(http: Http, url: str, method="GET", headers: Mapping[str, str] | None = None):
    if method not in {"HEAD", "GET"} or http.requests >= 24:
        raise DropError(Exit.NO_MEDIA, "The extractor needs a request outside the metadata budget.")
    selected = {
        key: val
        for key, val in (headers or {}).items()
        if key.casefold() in {"accept", "accept-language", "user-agent"}
    }
    async with http.open(url, method=method, headers=selected, tries=1, session=False) as response:
        if media_type(response).startswith(
            ("audio/", "video/", "image/")
        ) and "mpegurl" not in media_type(response):
            raise DropError(
                Exit.NO_MEDIA, "The extractor tried to read a media payload during discovery."
            )
        prefix = b""
        data = b""
        if method == "GET":
            stream = raw_stream(response, PROBE)
            prefix = await anext(stream, b"")
            if signature(prefix):
                raise DropError(
                    Exit.NO_MEDIA, "The extractor tried to read a media payload during discovery."
                )
            data = await read_small(response, 1024 * 1024, prefix=prefix, stream=stream)
        return data, str(response.url), dict(response.headers), response.status_code


def _video(fetch, url: str, collection: bool, allow_formats: bool):
    from yt_dlp import YoutubeDL
    from yt_dlp.networking import Request, Response
    from yt_dlp.utils import DownloadError, ExtractorError

    class GuardedYDL(YoutubeDL):
        def urlopen(self, req):
            if isinstance(req, str):
                req = Request(req)
            data, final, headers, status = fetch(req.url, req.method, req.headers)
            return Response(io.BytesIO(data), final, headers, status)

    params = {
        "quiet": True,
        "logger": _Silent(),
        "noprogress": True,
        "noplaylist": not collection,
        "playlistend": 201,
        "extract_flat": "in_playlist",
        "skip_download": True,
        "cachedir": False,
        "allowed_extractors": ["default", "-generic"],
        "js_runtimes": {},
        "remote_components": set(),
        "extractor_retries": 0,
        "ignore_no_formats_error": True,
        "retries": 0,
    }
    try:
        with GuardedYDL(params) as ydl:
            root = ydl.extract_info(url, download=False, process=False)
    except (DownloadError, ExtractorError) as error:
        reason = getattr(error, "msg", "").casefold()
        if "unsupported url" in reason or "no suitable" in reason:
            return []
        raise DropError(Exit.NO_MEDIA, "yt-dlp could not extract the page metadata.") from error
    if not isinstance(root, dict) or not allow_formats:
        return []
    if (
        root.get("availability") in {"private", "premium_only", "subscriber_only", "needs_auth"}
        or root.get("has_drm") is True
    ):
        raise DropError(Exit.RESTRICTED, "The extractor reported restricted media.")
    if root.get("is_live"):
        return []
    if root.get("_type") == "playlist":
        if not collection:
            return []
        entries = list(itertools.islice(root.get("entries") or (), 201))
        if len(entries) > 200 or any(
            not isinstance(entry, dict)
            or entry.get("_type") in {"url", "url_transparent", "playlist"}
            for entry in entries
        ):
            return []
    else:
        entries = [root]
    items: list[Item] = []
    for index, entry in enumerate(entries, 1):
        options = []
        if entry.get("has_drm"):
            raise DropError(Exit.RESTRICTED, "The extractor reported protected media.")
        formats = entry.get("formats") or [entry]
        formats = [
            item for item in formats[:240] if isinstance(item, dict) and not item.get("has_drm")
        ]
        audio = max(
            (
                fmt
                for fmt in formats
                if fmt.get("vcodec") == "none"
                and fmt.get("acodec") not in {"none", None}
                and fmt.get("protocol") in {"http", "https"}
                and isinstance(fmt.get("url"), str)
            ),
            key=lambda fmt: number(fmt.get("abr")) or 0,
            default=None,
        )
        for fmt in formats:
            protocol = fmt.get("protocol")
            if protocol not in {"http", "https", "m3u8_native", "m3u8", None}:
                continue
            is_audio = fmt.get("vcodec") == "none" and fmt.get("acodec") not in {"none", None}
            if is_audio and any(f.get("vcodec") not in {"none", None} for f in formats):
                continue
            kind = Kind.AUDIO if is_audio else Kind.VIDEO
            separate_audio = (
                audio
                if kind is Kind.VIDEO
                and fmt.get("acodec") == "none"
                and protocol in {"http", "https"}
                else None
            )
            option = candidate(
                url,
                fmt.get("url"),
                kind,
                name=text(entry.get("title")),
                width=integer(fmt.get("width")),
                height=integer(fmt.get("height")),
                fps=number(fmt.get("fps")),
                duration=number(entry.get("duration")),
                size=integer(fmt.get("filesize") or fmt.get("filesize_approx")),
                bitrate=number(fmt.get("tbr")),
                video_codec=text(fmt.get("vcodec")) if kind is Kind.VIDEO else "",
                audio_codec=text((separate_audio or fmt).get("acodec")).replace("none", ""),
                audio_url=str(separate_audio["url"]) if separate_audio else None,
                authorized_by="Download-permitted source metadata",
            )
            if option:
                if protocol in {"m3u8", "m3u8_native"}:
                    option = replace(option, protocol=Protocol.HLS)
                options.append(option)
        if not options:
            return []
        kind = Kind.VIDEO if any(option.kind is Kind.VIDEO for option in options) else Kind.AUDIO
        items.append(Item(text(entry.get("id")) or str(index), options, kind))
    return items


def _gallery(fetch, url: str, collection: bool):
    from gallery_dl import config, extractor
    from gallery_dl.extractor.message import Message
    from requests import Response, Session
    from requests.structures import CaseInsensitiveDict

    class GuardedSession(Session):
        def send(self, request, **kwargs):
            data, final, headers, status = fetch(request.url, request.method, request.headers)
            response = Response()
            response._content = data
            response.status_code = status
            response.url = final
            response.headers = CaseInsensitiveDict(headers)
            response.request = request
            return response

    config.clear()
    config.set(("extractor",), "retries", 0)
    instance = extractor.find(url)
    if instance is None or instance.category in {"generic", "ytdl"}:
        return []
    if instance.subcategory in {
        "user",
        "profile",
        "search",
        "tag",
        "favorites",
        "feed",
        "timeline",
    }:
        return []
    items: list[Item] = []
    seen = set()
    with GuardedSession() as session:
        session.trust_env = False
        instance.session = session
        for message, value, meta in itertools.islice(instance, 204):
            if message != Message.Url or not isinstance(meta, dict):
                continue
            if meta.get("private") is True or meta.get("download_enabled") is False:
                raise DropError(Exit.RESTRICTED, "The extractor reported restricted media.")
            if value in seen:
                continue
            seen.add(value)
            entry = candidate(
                url,
                value,
                name=text(meta.get("filename") or meta.get("title")),
                width=integer(meta.get("width")),
                height=integer(meta.get("height")),
                authorized_by="Download-permitted source metadata",
            )
            if not entry:
                continue
            items.append(Item(str(len(items) + 1), [entry], entry.kind))
    if (not collection and len(items) > 1) or len(items) > 200:
        return []
    return items


def _worker(pipe: Connection, engine: str, url: str, collection: bool, formats: bool, fixture):
    os.environ["YTDLP_NO_PLUGINS"] = "1"
    logging.disable(logging.CRITICAL)
    sink = _Silent()
    with pipe, redirect_stdout(sink), redirect_stderr(sink), asyncio.Runner() as loop:
        http = Http(fixture=fixture, timeout=6)

        def fetch(*args):
            return loop.run(_metadata(http, *args))

        try:
            items = (
                _video(fetch, url, collection, formats)
                if engine == "yt-dlp"
                else _gallery(fetch, url, collection)
            )
            pipe.send((items, None))
        except DropError as error:
            pipe.send(([], (error.code, str(error))))
        except (ImportError, OSError):
            pipe.send(([], (Exit.DEPENDENCY, f"The bundled {engine} extractor could not start.")))
        except Exception:
            pipe.send(([], (Exit.NO_MEDIA, f"{engine} could not parse the source metadata.")))
        finally:
            loop.run(http.client.aclose())


async def extract(engine: str, url: str, page: Page, http: Http) -> Resolution | None:
    video_only, explicit_collection = form(url)
    host = host_of(url)
    collection = not video_only and (
        page.collection
        or explicit_collection
        or under(host, "instagram.com")
        and urlsplit(url).path.startswith("/p/")
    )
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_worker, args=(sender, engine, url, collection, page.permitted, http.fixture)
    )
    with receiver, sender:
        try:
            process.start()
        except (OSError, RuntimeError) as error:
            raise DropError(Exit.DEPENDENCY, f"The {engine} worker could not start.") from error
        sender.close()
        try:
            async with asyncio.timeout(24):
                while not receiver.poll():
                    if not process.is_alive():
                        raise DropError(
                            Exit.DEPENDENCY, f"The {engine} worker stopped during discovery."
                        )
                    await asyncio.sleep(0.03)
                items, failure = receiver.recv()
        except TimeoutError as error:
            raise DropError(
                Exit.NETWORK, f"{engine} did not finish within its time limit."
            ) from error
        except EOFError as error:
            raise DropError(
                Exit.DEPENDENCY, f"The {engine} worker stopped during discovery."
            ) from error
        finally:
            process.join(timeout=0.1)
            if process.is_alive():
                with suppress(ProcessLookupError):
                    process.kill()
                process.join(timeout=2)
            process.close()
    if failure:
        raise DropError(*failure)
    if not items:
        return None
    if video_only and (len(items) != 1 or items[0].kind is not Kind.VIDEO):
        return None
    # An explicit link authorizes the listed files, while an open license may
    # cover alternative representations of the same primary item.
    if not page.license:
        allowed = page.offers | {entry.url for item in page.items for entry in item.candidates}
        filtered = []
        for item in items:
            entries: list[Candidate] = [
                entry for entry in item.candidates if entry.url in allowed and not entry.audio_url
            ]
            if not entries:
                return None
            filtered.append(Item(item.id, entries, item.kind))
        items = filtered
    return Resolution(engine, url, url, items, collection)
