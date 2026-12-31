import asyncio
import io
import itertools
import json
import logging
import multiprocessing
import os
import re
from collections.abc import Mapping
from contextlib import redirect_stderr, redirect_stdout, suppress
from dataclasses import replace
from multiprocessing.connection import Connection
from urllib.parse import parse_qs, urlsplit

from .backend_requests import anonymous_endpoint_headers
from .discovery import Page, candidate, open_license
from .errors import AuthenticationRequired, BotVerificationRequired, DropError, Exit
from .media import signature
from .model import Item, Kind, Protocol, Resolution, integer, number, text
from .network import (
    METADATA,
    PROBE,
    GuestCookies,
    Http,
    check_verification_page,
    media_type,
    raw_stream,
    read_small,
)
from .sources import form, host_of, instagram_post, under
from .urls import origin, resource_url

_RECOVERABLE_HTTP = frozenset({400, 404, 405, 406, 415, 422})
_HLS_FORMATS = {"m3u8_native", "m3u8"}
_FILE_FORMATS = {"http", "https", None}
_DOWNLOAD_FLAGS = (
    "can_download",
    "downloadable",
    "download_enabled",
    "download_allowed",
    "is_downloadable",
    "can_viewer_download",
    "is_video_downloadable",
)
_PUBLIC_HEADERS = {
    "accept",
    "accept-language",
    "user-agent",
    "sec-fetch-mode",
    "sec-fetch-site",
    "sec-fetch-dest",
    "sec-fetch-user",
}


class _Silent(io.TextIOBase):
    def write(self, value):
        return len(value)

    def debug(self, *args):
        pass

    warning = error = debug


def redacted_exception(error: Exception) -> str:
    value = re.sub(r"(?i)\b(?:https?|ftp)://[^\s<>\"']+", "[URL]", str(error))
    value = re.split(
        r"(?i)\b(?:check if this post is accessible|use\s+--(?:cookies(?:-from-browser)?|username|netrc)\b|please report this issue\b)",
        value,
        maxsplit=1,
    )[0]
    value = re.sub(
        r"""(?ix)\b((?:set-)?cookie|authorization|sessionid|(?:access|refresh|x-guest)[_-]token|csrf(?:token)?|password|api[_-]?key|signature)
        \s*["']?\s*[:=]\s*(?:bearer\s+)?(?:["'][^"']*["']|[^\s,;]+)""",
        r"\1=[redacted]",
        value,
    )
    value = re.sub(r"\b[A-Za-z0-9_-]{32,}\b", "[redacted]", value)
    value = text(" ".join(value.split()), 350)
    return f"{type(error).__name__}: {value}" if value else type(error).__name__


def _download_disabled(entry: dict) -> bool:
    return any(entry.get(key) is False for key in _DOWNLOAD_FLAGS)


def _check_instagram_product(product: dict) -> None:
    clips = product.get("clips_metadata")
    if _download_disabled(product) or isinstance(clips, dict) and _download_disabled(clips):
        raise DropError(Exit.RESTRICTED, "Instagram says downloads are disabled for this media.")


async def _metadata(
    http: Http,
    url: str,
    method="GET",
    headers: Mapping[str, str] | None = None,
    body: bytes | str | None = None,
    *,
    source: str = "",
):
    if http.requests >= 24:
        raise DropError(Exit.NO_MEDIA, "The lookup reached Dropcord's request limit.")
    content = body.encode("utf-8") if isinstance(body, str) else body
    endpoint_headers = anonymous_endpoint_headers(source, url, method, headers or {}, content)
    if method not in {"HEAD", "GET"} and (method != "POST" or not endpoint_headers):
        raise DropError(
            Exit.NO_MEDIA,
            "The extractor requested an API call outside the supported anonymous lookups.",
        )
    path = urlsplit(url).path
    if method == "POST" and content and path == "/youtubei/v1/player":
        # Drop age and content acknowledgments from the anonymous player request.
        payload = json.loads(content)
        for key in ("racyCheckOk", "contentCheckOk", "serviceIntegrityDimensions"):
            payload.pop(key, None)
        content = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    allowed = _PUBLIC_HEADERS
    if (
        http.guest
        and origin(url) == http.guest.origin
        and path == "/api/v1/web/get_ruling_for_content/"
    ):
        # Keep yt-dlp's public headers scoped to this Instagram guest lookup.
        allowed = allowed | {"x-asbd-id", "x-ig-app-id"}
    selected = {key: val for key, val in (headers or {}).items() if key.casefold() in allowed}
    if allowed != _PUBLIC_HEADERS:
        for key, val in (headers or {}).items():
            if key.casefold() == "x-ig-www-claim" and val == "0":
                selected[key] = val
            elif (
                key.casefold() == "origin"
                and val == f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
            ):
                selected[key] = val
    async with http.open(
        url,
        method=method,
        headers=selected,
        tries=1,
        allow=_RECOVERABLE_HTTP,
        endpoint_headers=endpoint_headers,
        content=content if method == "POST" else None,
    ) as response:
        if media_type(response).startswith(
            ("audio/", "video/", "image/")
        ) and "mpegurl" not in media_type(response):
            raise DropError(
                Exit.NO_MEDIA, "The extractor requested the media file during the details lookup."
            )
        prefix = b""
        data = b""
        if method in {"GET", "POST"}:
            stream = raw_stream(response, PROBE)
            prefix = await anext(stream, b"")
            if signature(prefix):
                raise DropError(
                    Exit.NO_MEDIA,
                    "The extractor requested the media file during the details lookup.",
                )
            data = await read_small(response, METADATA, prefix=prefix, stream=stream)
            if media_type(response) in {"text/html", "application/xhtml+xml"}:
                check_verification_page(str(response.url), data)
        return data, str(response.url), dict(response.headers), response.status_code


def _video(fetch, url: str, collection: bool):
    from yt_dlp import YoutubeDL
    from yt_dlp.networking import Request, Response
    from yt_dlp.networking.exceptions import HTTPError
    from yt_dlp.utils import DownloadError, ExtractorError, GeoRestrictedError

    photos_allowed = instagram_post(url)

    class GuardedYDL(YoutubeDL):
        def urlopen(self, req):
            if isinstance(req, str):
                req = Request(req)
            headers = self.params["http_headers"].copy()
            headers.update(req.headers)
            data, final, response_headers, status = fetch(req.url, req.method, headers, req.data)
            response = Response(io.BytesIO(data), final, response_headers, status)
            if status >= 400:
                raise HTTPError(response)
            return response

        def process_ie_result(self, ie_result, download=True, extra_info=None):
            if photos_allowed and ie_result.get("_dropcord_photo") is True:
                # Skip yt-dlp's video format selection for identified photos.
                return ie_result
            return super().process_ie_result(ie_result, download, extra_info)

    params = {
        "quiet": True,
        "logger": _Silent(),
        "noprogress": True,
        "noplaylist": not collection,
        "playlistend": 201 if collection else 1,
        "extract_flat": False if collection else "in_playlist",
        "skip_download": True,
        "simulate": True,
        "cachedir": False,
        "allowed_extractors": ["default", "-generic"],
        "js_runtimes": {},
        "remote_components": set(),
        "extractor_retries": 0,
        "check_formats": False,
        "retries": 0,
    }
    with GuardedYDL(params) as ydl:
        if under(host_of(url), "instagram.com"):
            from yt_dlp.extractor.instagram import InstagramIE

            class GuardedInstagram(InstagramIE):
                IE_NAME = InstagramIE.IE_NAME

                @classmethod
                def ie_key(cls):
                    return "Instagram"

                def _extract_product(self, product_info, *args, **kwargs):
                    product = (
                        product_info[0]
                        if isinstance(product_info, list) and product_info
                        else product_info
                    )
                    if isinstance(product, dict):
                        _check_instagram_product(product)
                    return super()._extract_product(product_info, *args, **kwargs)

                def _extract_product_media(self, product_media):
                    _check_instagram_product(product_media)
                    result = super()._extract_product_media(product_media)
                    if photos_allowed and product_media.get("media_type") == 1:
                        photos = _instagram_photo_formats(product_media)
                        if not photos:
                            raise DropError(
                                Exit.NO_MEDIA,
                                "Instagram didn't list an image file for this post item.",
                            )
                        result.update(_dropcord_photo=True, formats=photos)
                    return result

            ydl.add_info_extractor(GuardedInstagram())
        try:
            root = ydl.extract_info(url, download=False, process=True)
        except DownloadError as error:
            detail = error.exc_info[1] if error.exc_info else None
            if isinstance(detail, ExtractorError) and detail.expected:
                reason = detail.orig_msg.casefold()
                if "sign in to confirm you" in reason and "not a bot" in reason:
                    raise BotVerificationRequired(detail=redacted_exception(error)) from None
                if isinstance(detail, GeoRestrictedError) or reason.startswith(
                    "this video is drm protected"
                ):
                    message = (
                        "The site restricts this video by region."
                        if isinstance(detail, GeoRestrictedError)
                        else "This video is copy-protected."
                    )
                    raise DropError(
                        Exit.RESTRICTED, message, detail=redacted_exception(error)
                    ) from None
                if reason.startswith(
                    (
                        "login required",
                        "authentication required",
                        "this video is only available for registered users",
                        "the web client only works when logged-in",
                    )
                ):
                    raise AuthenticationRequired(
                        origin(url),
                        "The site requires sign-in for this media.",
                        detail=redacted_exception(error),
                    ) from None
            raise
    if not isinstance(root, dict):
        return []
    if root.get("availability") == "needs_auth":
        raise AuthenticationRequired(origin(url), "The site requires sign-in for this media.")
    if (
        root.get("availability") in {"private", "premium_only", "subscriber_only"}
        or root.get("has_drm") is True
        or _download_disabled(root)
    ):
        raise DropError(
            Exit.RESTRICTED, "The source restricts access to or download of this media."
        )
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
        if entry.get("has_drm") or _download_disabled(entry):
            raise DropError(
                Exit.RESTRICTED, "This item is protected or the source has disabled downloads."
            )
        formats = entry.get("formats") or [entry]
        formats = [
            item for item in formats[:240] if isinstance(item, dict) and not item.get("has_drm")
        ]
        if photos_allowed and entry.get("_dropcord_photo") is True:
            name = text(entry.get("title"))
            if name.startswith("Video by "):
                name = "Photo by " + name.removeprefix("Video by ")
            for fmt in formats:
                option = candidate(
                    url,
                    fmt.get("url"),
                    Kind.IMAGE,
                    name=name,
                    width=integer(fmt.get("width")),
                    height=integer(fmt.get("height")),
                )
                if option:
                    options.append(option)
            if not options:
                return []
            items.append(Item(text(entry.get("id")) or str(index), options, Kind.IMAGE))
            continue
        formats = [fmt for fmt in formats if fmt.get("protocol") in _HLS_FORMATS | _FILE_FORMATS]
        has_video = any(fmt.get("vcodec") != "none" for fmt in formats)
        audio = [
            fmt
            for fmt in reversed(formats)
            if fmt.get("vcodec") == "none"
            and fmt.get("acodec") != "none"
            and isinstance(fmt.get("url"), str)
        ]
        for fmt in formats:
            protocol = fmt.get("protocol")
            is_audio = fmt.get("vcodec") == "none"
            if is_audio and (has_video or fmt.get("acodec") == "none"):
                continue
            kind = Kind.AUDIO if is_audio else Kind.VIDEO
            separate_audio = None
            if kind is Kind.VIDEO and fmt.get("acodec") == "none":
                separate_audio = max(
                    audio,
                    key=lambda track: (
                        (track.get("protocol") in _HLS_FORMATS) == (protocol in _HLS_FORMATS),
                        number(track.get("abr")) or 0,
                        track.get("acodec") is not None,
                    ),
                    default=None,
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
                audio_protocol=Protocol.HLS
                if separate_audio and separate_audio.get("protocol") in _HLS_FORMATS
                else Protocol.FILE,
                license=open_license(entry.get("license_url") or entry.get("license")),
                authorized_by="Source download metadata" if fmt.get("downloadable") is True else "",
            )
            if option:
                if protocol in _HLS_FORMATS:
                    option = replace(option, protocol=Protocol.HLS)
                options.append(option)
        if not options:
            return []
        kind = Kind.VIDEO if any(option.kind is Kind.VIDEO for option in options) else Kind.AUDIO
        items.append(Item(text(entry.get("id")) or str(index), options, kind))
    return items


def _instagram_photo_formats(product: dict) -> list[dict]:
    versions = product.get("image_versions2")
    renditions = versions.get("candidates") if isinstance(versions, dict) else None
    if not isinstance(renditions, list):
        return []

    original_width = integer(product.get("original_width")) or 0
    original_height = integer(product.get("original_height")) or 0
    formats: list[dict] = []
    highest = (False, 0)
    for rendition in renditions[:40]:
        if not isinstance(rendition, dict) or not isinstance(address := rendition.get("url"), str):
            continue
        try:
            parts = urlsplit(address)
            host = parts.hostname or ""
            transform = parse_qs(parts.query, max_num_fields=64).get("stp", [""])[0]
        except ValueError:
            continue
        if parts.scheme != "https" or not (
            under(host, "cdninstagram.com") or under(host, "fbcdn.net")
        ):
            continue

        # Skip preview crops. Fit presets cap the declared original size.
        resize = re.search(r"(?:^|_)([ps])([1-9]\d{0,4})x([1-9]\d{0,4})(?:_|$)", transform)
        if resize and resize[1] == "p":
            continue
        width = integer(rendition.get("width")) or 0
        height = integer(rendition.get("height")) or 0
        if not (width and height) and original_width and original_height:
            scale = (
                min(1, int(resize[2]) / original_width, int(resize[3]) / original_height)
                if resize
                else 1
            )
            width, height = round(original_width * scale), round(original_height * scale)
        quality = (resize is None and not (width and height), width * height)
        if quality > highest:
            highest = quality
            formats.clear()
        if quality == highest:
            formats.append({"url": address, "width": width or None, "height": height or None})
    return formats


def _gallery(fetch, url: str, collection: bool) -> Resolution | None:
    from gallery_dl import config, exception, extractor
    from gallery_dl.extractor.message import Message
    from requests import Response
    from requests.structures import CaseInsensitiveDict
    from requests.utils import get_encoding_from_headers

    def send(request, **_):
        data, final, headers, status = fetch(
            request.url, request.method, request.headers, request.body
        )
        response = Response()
        response._content = data
        response.status_code = status
        response.url = final
        response.headers = CaseInsensitiveDict(headers)
        response.encoding = get_encoding_from_headers(response.headers)
        response.request = request
        return response

    config.clear()
    config.set(("extractor",), "retries", 0)
    config.set(("extractor",), "cookies", [])
    config.set(("extractor",), "cookies-update", False)
    config.set(("extractor",), "proxy-env", False)
    config.set(("extractor",), "input", False)
    config.set(("cache",), "file", ":memory:")
    instance = extractor.find(url)
    if instance is None or instance.category in {"generic", "ytdl"}:
        return None
    if instance.subcategory in {
        "user",
        "profile",
        "search",
        "tag",
        "favorites",
        "feed",
        "timeline",
    }:
        return None
    items: list[Item] = []
    seen = set()
    external = None
    reddit_post = instance.category == "reddit" and instance.subcategory == "submission"
    pinterest_pin = instance.category == "pinterest" and instance.subcategory == "pin"
    tweet_id = (
        instance.tweet_id
        if instance.category == "twitter" and instance.subcategory == "tweet"
        else None
    )
    selected_attachment = (
        re.search(r"/(?:photo|video)/([1-4])/?\Z", urlsplit(url).path) if tweet_id else None
    )
    initialize_session = instance._init_session

    def guard_session():
        initialize_session()
        session = instance.session
        session.trust_env = False
        session.send = send

    instance._init_session = guard_session
    try:
        for message, value, meta in itertools.islice(instance, 204):
            if (
                not isinstance(value, str)
                or not isinstance(meta, dict)
                or message not in {Message.Url, Message.Queue}
            ):
                continue
            if meta.get("private") is True or _download_disabled(meta):
                raise DropError(
                    Exit.RESTRICTED, "The source restricts access to or download of this media."
                )
            if message == Message.Queue:
                if reddit_post and value == meta.get("url") and not meta.get("comment"):
                    external = resource_url(url, value)
                continue
            if tweet_id and (
                str(meta.get("tweet_id")) != tweet_id
                or selected_attachment
                and meta.get("num") != int(selected_attachment[1])
            ):
                continue
            if reddit_post and isinstance(meta.get("gallery_data"), dict):
                collection = True
            if reddit_post and value.startswith("ytdl:https://v.redd.it/"):
                manifest = value.removeprefix("ytdl:")
                if urlsplit(manifest).path.endswith((".mpd", ".m3u8")):
                    value = manifest
            if pinterest_pin and (meta.get("carousel_data") or meta.get("story_pin_data")):
                collection = True
            if pinterest_pin and value.startswith("ytdl:") and meta.get("_ytdl_manifest") == "hls":
                manifest = value.removeprefix("ytdl:")
                parts = urlsplit(manifest)
                if (
                    parts.scheme == "https"
                    and re.fullmatch(r"v\d*\.pinimg\.com", parts.hostname or "")
                    and parts.path.endswith(".m3u8")
                ):
                    value = manifest
            key = (meta.get("num") if pinterest_pin and collection else None, value)
            if key in seen:
                continue
            seen.add(key)
            entry = candidate(
                url,
                value,
                name=text(meta.get("filename") or meta.get("title")),
                width=integer(meta.get("width")),
                height=integer(meta.get("height")),
                license=open_license(
                    meta.get("license_url") or meta.get("license_name") or meta.get("license")
                ),
                authorized_by="Source download metadata"
                if meta.get("downloadable") is True
                else "",
            )
            if not entry or pinterest_pin and collection and entry.kind is Kind.AUDIO:
                continue
            if pinterest_pin:
                if not collection and meta.get("is_video") is True and entry.kind is Kind.IMAGE:
                    continue
                permission = (
                    "is_eligible_for_video_download"
                    if entry.kind is Kind.VIDEO
                    else "is_eligible_for_image_download"
                )
                if meta.get(permission) is False:
                    raise DropError(
                        Exit.RESTRICTED,
                        "Pinterest says this media is ineligible for download.",
                    )
            items.append(Item(str(len(items) + 1), [entry], entry.kind))
    except (exception.AuthRequired, exception.AuthenticationError) as error:
        raise AuthenticationRequired(
            origin(url),
            "The site requires sign-in for this media.",
            detail=redacted_exception(error),
        ) from None
    finally:
        if instance.session:
            instance.session.cookies.clear()
            instance.session.close()
    collection |= bool(tweet_id and not selected_attachment and len(items) > 1)
    if (not collection and len(items) > 1) or len(items) > 200:
        return None
    if items or external:
        return Resolution("gallery-dl", url, url, items, collection, None if items else external)
    return None


def _worker(pipe: Connection, engine: str, url: str, collection: bool, fixture):
    os.environ["YTDLP_NO_PLUGINS"] = "1"
    logging.disable(logging.CRITICAL)
    sink = _Silent()
    with pipe, redirect_stdout(sink), redirect_stderr(sink), asyncio.Runner() as loop:
        guest = (
            GuestCookies(origin(url), frozenset({"csrftoken"}))
            if under(host_of(url), "instagram.com")
            else None
        )
        http = Http(fixture=fixture, timeout=6, guest=guest)

        def fetch(target, *args):
            try:
                return loop.run(_metadata(http, target, *args, source=url))
            except DropError as error:
                if type(error) is DropError and error.code is Exit.RESTRICTED:
                    parts = urlsplit(target)
                    if under(parts.hostname or "", "instagram.com") and re.fullmatch(
                        r"/api/v1/media/\d+/info/", parts.path
                    ):
                        raise DropError(
                            error.code, f"Couldn't look up the Instagram post. {error}"
                        ) from error
                    if (
                        under(parts.hostname or "", "pinterest.com")
                        and parts.path == "/resource/PinResource/get/"
                    ):
                        raise DropError(
                            error.code, f"Couldn't look up the Pinterest pin. {error}"
                        ) from error
                raise

        try:
            if engine == "yt-dlp":
                items = _video(fetch, url, collection)
                result = Resolution(engine, url, url, items, collection) if items else None
            else:
                result = _gallery(fetch, url, collection)
            pipe.send((result, None))
        except DropError as error:
            challenge = error.origin if isinstance(error, AuthenticationRequired) else None
            detail = f"{engine}: {error.detail}" if error.detail else ""
            pipe.send((None, (error.code, str(error), challenge, detail)))
        except ImportError as error:
            pipe.send(
                (
                    None,
                    (
                        Exit.DEPENDENCY,
                        f"Couldn't load the bundled {engine} extractor.",
                        None,
                        redacted_exception(error),
                    ),
                )
            )
        except Exception as error:
            # Treat unsupported links as misses. Send other errors back with request data redacted.
            detail = redacted_exception(error)
            if (
                "unsupported url" in detail.casefold()
                or "no suitable extractor" in detail.casefold()
            ):
                pipe.send((None, None))
            else:
                pipe.send(
                    (
                        None,
                        (
                            Exit.NO_MEDIA,
                            f"Couldn't look up media with {engine}.",
                            None,
                            detail,
                        ),
                    )
                )
        finally:
            loop.run(http.__aexit__(None, None, None))


async def extract(engine: str, url: str, page: Page, http: Http) -> Resolution | None:
    video_only, explicit_collection = form(url)
    collection = not video_only and (page.collection or explicit_collection or instagram_post(url))
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_worker, args=(sender, engine, url, collection, http.fixture))
    with receiver, sender:
        try:
            process.start()
        except (OSError, RuntimeError) as error:
            raise DropError(Exit.DEPENDENCY, f"Couldn't start the {engine} extractor.") from error
        sender.close()
        try:
            async with asyncio.timeout(24):
                while not receiver.poll():
                    if not process.is_alive():
                        raise DropError(
                            Exit.DEPENDENCY,
                            f"The {engine} extractor stopped before finishing the lookup.",
                        )
                    await asyncio.sleep(0.03)
                result, failure = receiver.recv()
        except TimeoutError as error:
            raise DropError(Exit.NETWORK, f"The {engine} media lookup timed out.") from error
        except EOFError as error:
            raise DropError(
                Exit.DEPENDENCY, f"The {engine} extractor stopped before finishing the lookup."
            ) from error
        finally:
            process.join(timeout=0.1)
            if process.is_alive():
                with suppress(ProcessLookupError):
                    process.kill()
                process.join(timeout=2)
            process.close()
    if failure:
        code, message, challenge_origin, detail = failure
        if challenge_origin is not None:
            raise AuthenticationRequired(challenge_origin, message, detail=detail)
        raise DropError(code, message, detail=detail)
    if result and video_only and (len(result.items) != 1 or result.items[0].kind is not Kind.VIDEO):
        return None
    return result
