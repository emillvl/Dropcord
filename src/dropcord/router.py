from collections.abc import AsyncGenerator
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

import httpx

from .browser import render
from .discovery import Page, inspect_html
from .errors import AuthenticationRequired, DropError, Exit
from .extractors import extract, redacted_exception
from .media import hint, signature
from .model import Candidate, Item, Kind, Protocol, Resolution
from .network import (
    METADATA,
    PROBE,
    Http,
    check_verification_page,
    content_range,
    length,
    media_type,
    raw_stream,
    read_small,
)
from .sources import NATIVE, extractable_post, form, instagram_post, pinterest_pin_id
from .storage import supplied_name
from .streams import manifest_options, manifest_type
from .terminal import trace
from .transfer import Seed
from .urls import origin


@dataclass(slots=True)
class Discovery:
    result: Resolution
    seed: Seed | None = None


class Router:
    def __init__(self, http: Http, info: bool):
        self.http = http
        self.info = info
        self.visited: set[str] = set()
        self.remaining = 10
        self.failures: list[DropError] = []

    def reject(self, error: DropError) -> None:
        trace(f"Lookup failed (exit {error.code}). {error.detail or redacted_exception(error)}")
        if error.stops_discovery:
            raise error
        self.failures.append(error)

    def error(self) -> DropError:
        for code in (
            Exit.DEPENDENCY,
            Exit.NETWORK,
            Exit.EXPIRED,
            Exit.PROCESSING,
            Exit.INVALID_MEDIA,
        ):
            for error in self.failures:
                if error.code is code:
                    return error
        for error in self.failures:
            if error.code is Exit.NO_MEDIA:
                return error
        return DropError(Exit.NO_MEDIA, "No supported download found for this link.")

    async def resolve(
        self, original: str, url: str | None = None, depth: int = 0
    ) -> AsyncGenerator[Discovery]:
        url = url or original
        key = url.partition("#")[0]
        if key in self.visited or depth > 3 or self.remaining <= 0:
            return
        self.visited.add(key)
        self.remaining -= 1
        page = Page()
        landed = url
        try:
            async for result, inspected, canonical in self._initial(original, url):
                landed = canonical
                if inspected:
                    page = inspected
                if result:
                    yield result
                    return
        except DropError as error:
            self.reject(error)
        except httpx.TransportError:
            self.reject(DropError(Exit.NETWORK, "The connection closed while checking the link."))

        if page.restricted:
            raise DropError(Exit.RESTRICTED, "The page says downloads are disabled.")
        for resolve in NATIVE:
            try:
                found = await resolve(self.http, landed)
            except DropError as error:
                self.reject(error)
                continue
            if found and found.items:
                trace(
                    f"{found.source} found {sum(len(item.candidates) for item in found.items)} media options."
                )
                yield Discovery(replace(found, original=original))

        if extractable_post(landed):
            prefer_video = page.video or form(landed)[0] or instagram_post(landed)
            engines = (
                ("yt-dlp", "gallery-dl")
                if prefer_video and not pinterest_pin_id(landed)
                else ("gallery-dl", "yt-dlp")
            )
            for engine in engines:
                trace(f"Looking for media with {engine}.")
                try:
                    found = await extract(engine, landed, page, self.http)
                except DropError as error:
                    self.reject(error)
                    continue
                if (
                    found
                    and found.items
                    and (not page.collection or len(found.items) >= len(page.items))
                ):
                    trace(
                        f"{engine} found {sum(len(item.candidates) for item in found.items)} media options."
                    )
                    yield Discovery(replace(found, original=original))
                elif found and found.linked_media:
                    trace(f"{engine} found a media link on another site.")
                    async for nested in self.resolve(original, found.linked_media, depth + 1):
                        yield nested
                else:
                    trace(f"{engine} found no media options.")

        if page.ambiguous:
            self.reject(
                DropError(
                    Exit.NO_MEDIA,
                    "This page has several possible downloads. Use the link to the item or collection you want.",
                )
            )
        if page.items:
            trace(
                f"The page lists {sum(len(item.candidates) for item in page.items)} media options."
            )
            yield Discovery(Resolution("Webpage", original, landed, page.items, page.collection))
        for embed in dict.fromkeys(page.embeds[:6]):
            # Check permission on the embedded page. Keep video requests scoped to video.
            async for nested in self.resolve(original, embed, depth + 1):
                if page.video and not any(
                    option.kind is Kind.VIDEO
                    for item in nested.result.items
                    for option in item.candidates
                ):
                    continue
                yield nested
        if page.dynamic and page.permitted and depth < 2:
            trace("Checking the page in the bundled browser.")
            try:
                rendered = await render(self.http, landed, page)
            except DropError as error:
                self.reject(error)
            else:
                if rendered.items:
                    trace(
                        f"The browser found {sum(len(item.candidates) for item in rendered.items)} media options."
                    )
                    yield Discovery(
                        Resolution(
                            "Rendered webpage",
                            original,
                            landed,
                            rendered.items,
                            rendered.collection,
                        )
                    )

    async def _initial(self, original: str, url: str):
        headers = {}
        if self.info:
            known_size = None
            try:
                async with self.http.open(
                    url, method="HEAD", allow=frozenset({400, 401, 403, 404, 405, 501}), tries=1
                ) as head:
                    declared = media_type(head)
                    protocol, metadata = hint(urlsplit(str(head.url)).path, declared)
                    known_size = length(head) if head.status_code == 200 else None
                    if (
                        known_size is not None
                        and known_size <= 8
                        and metadata
                        and declared.startswith(("video/", "audio/", "image/"))
                    ):
                        option = Candidate(
                            str(head.url),
                            metadata.kind,
                            protocol,
                            metadata.extension,
                            declared,
                            size=known_size,
                        )
                        yield (
                            Discovery(
                                Resolution(
                                    "HTTP headers",
                                    original,
                                    str(head.url),
                                    [Item("1", [option], metadata.kind)],
                                )
                            ),
                            None,
                            str(head.url),
                        )
                        return
            except DropError as error:
                if error.stops_discovery:
                    raise
            headers["Range"] = (
                f"bytes=0-{max(0, min(PROBE, (known_size - 1) if known_size else PROBE) - 1)}"
            )

        async with self.http.open(
            url, headers=headers, allow=frozenset({416}) if self.info else frozenset()
        ) as response:
            if response.status_code != 416:
                async for value in self._classify(original, url, response):
                    yield value
                return
        async with self.http.open(url) as response:
            async for value in self._classify(original, url, response):
                yield value

    async def _classify(self, original, requested, response):
        landed = str(response.url)
        mime = media_type(response)
        stream = raw_stream(response, PROBE)
        prefix = await anext(stream, b"")
        protocol = manifest_type(prefix)
        media = signature(prefix)
        canonical = (
            requested
            if response.history == []
            and response.request.url == response.url
            and _wire_equals(requested, landed)
            else landed
        )
        trace(
            f"HTTP {response.status_code}. Response type: {'playlist' if protocol else 'media' if media else 'metadata'}."
        )
        if protocol:
            if response.status_code == 206:
                canonical, body = await self.http.metadata(canonical)
            else:
                body = await read_small(response, METADATA, prefix=prefix, stream=stream)
            option = Candidate(
                canonical,
                Kind.VIDEO,
                protocol,
                name=supplied_name(canonical),
                authorized_by="Explicit manifest URL",
            )
            options = manifest_options(canonical, body, option)
            if (
                not self.info
                and protocol is Protocol.DASH
                and any(entry.kind is Kind.VIDEO for entry in options)
            ):
                options = [entry for entry in options if entry.kind is Kind.VIDEO]
            yield (
                Discovery(
                    Resolution(
                        "HTTP manifest", original, canonical, [Item("1", options, options[0].kind)]
                    )
                ),
                None,
                landed,
            )
        elif media and (not form(original)[0] or media.kind is Kind.VIDEO):
            extent = content_range(response)
            option = Candidate(
                canonical,
                media.kind,
                Protocol.FILE,
                media.extension,
                mime,
                supplied_name(canonical, response.headers.get("content-disposition")),
                media.width,
                media.height,
                size=extent[2] if extent else length(response),
                authorized_by="Explicit file URL",
            )
            seed = None if self.info else Seed(response, prefix, stream)
            # Inspect the finished file to distinguish audio-only containers and animations.
            kind = Kind.VIDEO if form(original)[0] else Kind.UNKNOWN
            yield (
                Discovery(
                    Resolution("Direct HTTP", original, canonical, [Item("1", [option], kind)]),
                    seed,
                ),
                None,
                landed,
            )
        elif mime in {"text/html", "application/xhtml+xml"} or prefix.lstrip().lower().startswith(
            (b"<!doctype html", b"<html", b"<head", b"<meta")
        ):
            if response.status_code == 206:
                canonical, body = await self.http.metadata(canonical)
            else:
                body = await read_small(response, METADATA, prefix=prefix, stream=stream)
            check_verification_page(landed, body)
            if not _wire_equals(requested, landed) and urlsplit(landed).path.rstrip("/") in {
                "/login",
                "/accounts/login",
                "/signin",
                "/sign-in",
                "/i/flow/login",
            }:
                raise AuthenticationRequired(
                    origin(landed), "The site redirected this request to its sign-in page."
                )
            page = inspect_html(landed, body, video_only=form(original)[0] or form(landed)[0])
            yield None, page, landed
        else:
            raise DropError(
                Exit.NO_MEDIA if self.info else Exit.INVALID_MEDIA,
                "The response didn't contain a supported media file or page.",
            )


def _wire_equals(original: str, landed: str) -> bool:
    return httpx.URL(original).copy_with(fragment=None) == httpx.URL(landed)
