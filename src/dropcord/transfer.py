import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from .errors import DropError, Exit
from .network import Http, content_range, length, raw_stream
from .storage import enough_space, os_error


@dataclass(slots=True)
class Seed:
    response: httpx.Response
    prefix: bytes
    stream: AsyncIterator[bytes]


Progress = Callable[[int, int | None], None]


@dataclass(slots=True)
class Transfer:
    http: Http
    path: Path
    progress: Progress | None = None
    received: int = 0
    expected: int | None = None
    etag: str = ""
    identity: str = ""
    next_check: int = 0

    def reset(self) -> None:
        self.received = 0
        self.expected = None
        self.etag = ""
        self.identity = ""
        self.next_check = 0

    async def write(self, response: httpx.Response, seed: Seed | None = None) -> None:
        if response.status_code == 416:
            self.reset()
            raise httpx.ReadError("The server did not confirm resume")
        if response.status_code == 206:
            extent = content_range(response)
            if (
                not self.received
                or not extent
                or extent[0] != self.received
                or extent[1] + 1 != extent[2]
                or extent[2] != self.expected
                or response.headers.get("etag") != self.etag
                or str(response.url) != self.identity
            ):
                self.reset()
                raise httpx.ReadError("The server did not confirm the resumed entity")
        elif response.status_code == 200:
            self.reset()
            self.identity = str(response.url)
            self.expected = length(response)
            etag = response.headers.get("etag", "")
            if etag.startswith('"') and etag.endswith('"') and self.expected is not None:
                self.etag = etag
        else:
            raise DropError(
                Exit.INVALID_MEDIA, "The server did not return a complete media response."
            )

        source = seed.stream if seed else raw_stream(response)
        if self.expected is not None:
            enough_space(self.path.parent, self.expected - self.received)

        start = self.received
        update_at = 0.0
        with self.path.open("ab" if start else "wb") as destination:
            if seed and seed.prefix:
                destination.write(seed.prefix)
                self.received += len(seed.prefix)
            async for block in source:
                if self.received + len(block) >= self.next_check:
                    enough_space(self.path.parent, len(block))
                    self.next_check = self.received + 8 * 1024 * 1024
                if self.expected is not None and self.received + len(block) > self.expected:
                    raise DropError(
                        Exit.INVALID_MEDIA, "The server sent more bytes than it declared."
                    )
                destination.write(block)
                self.received += len(block)
                if self.progress and time.monotonic() >= update_at:
                    self.progress(self.received, self.expected)
                    update_at = time.monotonic() + 0.2
            if self.expected is not None and self.expected != self.received:
                raise httpx.ReadError("The transfer ended early")
            if not self.received:
                raise DropError(Exit.INVALID_MEDIA, "The media response was empty.")
            destination.flush()
            os.fsync(destination.fileno())
        if self.progress:
            self.progress(self.received, self.expected)

    async def fetch(self, url: str, seed: Seed | None = None) -> Path:
        try:
            for attempt in range(3):
                try:
                    if seed and attempt == 0:
                        try:
                            await self.write(seed.response, seed)
                        finally:
                            await seed.response.aclose()
                    else:
                        headers = {}
                        if self.received and self.etag:
                            headers = {"Range": f"bytes={self.received}-", "If-Range": self.etag}
                        async with self.http.open(
                            url, headers=headers, allow=frozenset({416})
                        ) as response:
                            await self.write(response)
                    return self.path
                except httpx.TransportError as error:
                    if attempt == 2:
                        raise DropError(
                            Exit.NETWORK, "The transfer was interrupted before completion."
                        ) from error
                    if not self.etag:
                        self.reset()
                    await asyncio.sleep(0.25 * (attempt + 1))
        except OSError as error:
            raise os_error(error, Exit.STORAGE) from error
        raise DropError(Exit.INTERNAL, "The transfer did not finish.")
