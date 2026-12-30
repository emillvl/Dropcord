import asyncio
import ipaddress
import re
import socket
import ssl
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

import certifi
import httpcore
import httpx

from .errors import DropError, Exit
from .urls import origin, resource_url, validate_url

CHUNK = 128 * 1024
PROBE = 8192
METADATA = 2 * 1024 * 1024
_RANGE = re.compile(r"bytes (\d{1,18})-(\d{1,18})/(\d{1,18})\Z")
_REDIRECTS = {301, 302, 303, 307, 308}


@dataclass(frozen=True, slots=True)
class Session:
    origin: tuple[str, str, int]
    authorization: str


class AddressPolicy(httpcore.AsyncNetworkBackend):
    """Resolve and connect to the same checked address, retaining TLS SNI and Host."""

    def __init__(self, fixture: tuple[str, str, int] | None = None):
        self.fixture = fixture
        self.backend = httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            async with asyncio.timeout(timeout):
                rows = await asyncio.get_running_loop().getaddrinfo(
                    host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
                )
                addresses = list(dict.fromkeys(str(address[0]) for _, _, _, _, address in rows))
                if not addresses or any(
                    not self.permitted(address, host, port) for address in addresses
                ):
                    raise DropError(
                        Exit.RESTRICTED, "A request targeted a non-public network address."
                    )
                last = None
                for address in addresses:
                    try:
                        return await self.backend.connect_tcp(
                            address, port, timeout, local_address, socket_options
                        )
                    except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                        last = error
                raise httpcore.ConnectError("No reachable public address") from last
        except (OSError, TimeoutError) as error:
            raise httpcore.ConnectError("DNS or connect failed") from error

    def permitted(self, address: str, host: str, port: int) -> bool:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if self.fixture and self.fixture[1:] == (host, port) and ip.is_loopback:
            return True
        if isinstance(ip, ipaddress.IPv6Address) and (
            ip.is_site_local or ip.sixtofour or ip.teredo
        ):
            return False
        return ip.is_global and not ip.is_multicast and not ip.is_reserved

    async def connect_unix_socket(self, *args, **kwargs):
        raise httpcore.ConnectError("Unix sockets are disabled")

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class Transport(httpx.AsyncHTTPTransport):
    def __init__(self, policy: AddressPolicy):
        # HTTPX 0.28.1's adapter handles exception and streaming conversion.
        # HTTPcore owns sockets and exposes a configurable backend.
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl.create_default_context(cafile=certifi.where()),
            max_connections=8,
            max_keepalive_connections=4,
            keepalive_expiry=15,
            network_backend=policy,
        )


class Http:
    def __init__(
        self,
        *,
        fixture: tuple[str, str, int] | None = None,
        timeout: float = 15,
        session: Session | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.fixture = fixture
        self.session = session
        self.requests = 0
        self.client = httpx.AsyncClient(
            transport=transport or Transport(AddressPolicy(fixture)),
            timeout=httpx.Timeout(timeout, connect=min(timeout, 8), pool=min(timeout, 5)),
            trust_env=False,
            headers={"User-Agent": "Dropcord/0.4", "Accept-Encoding": "identity"},
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.client.aclose()

    @asynccontextmanager
    async def open(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: Mapping[str, str] | None = None,
        allow: frozenset[int] = frozenset(),
        tries: int = 2,
        session: bool = True,
    ) -> AsyncIterator[httpx.Response]:
        response = await self._request(url, method, headers, allow, tries, session)
        try:
            yield response
        finally:
            await response.aclose()

    async def _request(self, url, method, headers, allow, tries, session) -> httpx.Response:
        seen: set[str] = set()
        base_headers = httpx.Headers(headers)
        for key in ("Cookie", "Authorization", "Proxy-Authorization", "Host"):
            base_headers.pop(key, None)
        for _ in range(7):
            try:
                validate_url(url)
                # HTTPX preserves raw ASCII path and query escapes when building the request.
                wire = httpx.URL(url).copy_with(fragment=None)
            except (DropError, httpx.InvalidURL, ValueError) as error:
                raise DropError(
                    Exit.NO_MEDIA, "A media reference used an invalid network URL."
                ) from error
            if wire.username or wire.password or str(wire) in seen:
                raise DropError(Exit.NETWORK, "Too many redirects or a redirect loop.")
            seen.add(str(wire))
            current_origin = origin(str(wire))
            if self.fixture and current_origin != self.fixture:
                raise DropError(
                    Exit.RESTRICTED, "The fixture redirected outside its isolated origin."
                )
            if urlsplit(url).hostname in {"localhost", "localhost."}:
                raise DropError(Exit.RESTRICTED, "A request targeted a non-public network address.")
            for attempt in range(tries):
                if self.requests >= 8192:
                    raise DropError(Exit.NETWORK, "The request budget for this job was exhausted.")
                self.requests += 1
                request = self.client.build_request(method, wire, headers=base_headers)
                request.headers.pop("Cookie", None)
                if session and self.session and self.session.origin == current_origin:
                    request.headers["Authorization"] = self.session.authorization
                try:
                    response = await self.client.send(request, stream=True, follow_redirects=False)
                except httpx.TransportError as error:
                    if attempt + 1 == tries:
                        raise DropError(
                            Exit.NETWORK, "The server connection failed or timed out."
                        ) from error
                else:
                    if (
                        response.status_code not in {408, 500, 502, 503, 504}
                        or attempt + 1 == tries
                    ):
                        break
                    await response.aclose()
                await asyncio.sleep(0.25 * (attempt + 1))
            if response.status_code not in _REDIRECTS:
                if response.status_code in allow or 200 <= response.status_code < 300:
                    return response
                await response.aclose()
                raise status_error(response)
            target = resource_url(str(wire), response.headers.get("location"))
            await response.aclose()
            if not target or (wire.scheme == "https" and origin(target)[0] != "https"):
                raise DropError(Exit.RESTRICTED, "The server returned an unsafe redirect.")
            if origin(target) != current_origin:
                base_headers.pop("Referer", None)
            url = target
        raise DropError(Exit.NETWORK, "Too many redirects.")

    async def metadata(self, url: str, *, limit: int = METADATA) -> tuple[str, bytes]:
        async with self.open(url) as response:
            return str(response.url), await read_small(response, limit)


def status_error(response: httpx.Response) -> DropError:
    status = response.status_code
    if status in {401, 402, 403, 407, 423, 451}:
        return DropError(Exit.RESTRICTED, f"The server restricted access (HTTP {status}).")
    if status == 429:
        delay = response.headers.get("retry-after", "")
        suffix = (
            f" Retry after {delay} seconds."
            if delay.isascii() and delay.isdigit() and len(delay) < 9
            else " Try again later."
        )
        return DropError(Exit.RATE_LIMITED, f"The server rate limited the request.{suffix}")
    if status == 410:
        return DropError(Exit.EXPIRED, "The media link has expired or been removed (HTTP 410).")
    if status == 408 or status >= 500:
        return DropError(
            Exit.NETWORK, f"The server could not complete the request (HTTP {status})."
        )
    return DropError(Exit.NO_MEDIA, f"The resource is unavailable (HTTP {status}).")


def length(response: httpx.Response) -> int | None:
    value = response.headers.get("content-length", "")
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 19 else None


def content_range(response: httpx.Response) -> tuple[int, int, int] | None:
    match = _RANGE.fullmatch(response.headers.get("content-range", ""))
    if not match:
        return None
    start, end, total = map(int, match.groups())
    return (start, end, total) if start <= end < total else None


def media_type(response: httpx.Response) -> str:
    return response.headers.get("content-type", "").partition(";")[0].strip().lower()


def raw_stream(response: httpx.Response, size: int = CHUNK) -> AsyncIterator[bytes]:
    if response.headers.get("content-encoding", "identity").casefold() != "identity":
        raise DropError(Exit.NO_MEDIA, "The server used an unsupported transfer encoding.")
    return response.aiter_raw(size)


async def read_small(
    response: httpx.Response, limit: int, *, prefix: bytes = b"", stream=None
) -> bytes:
    extent = length(response)
    if extent is not None and extent > limit:
        raise DropError(Exit.NO_MEDIA, "The resource exceeded the metadata size limit.")
    result = bytearray(prefix)
    source = stream if stream is not None else raw_stream(response, min(limit + 1, CHUNK))
    try:
        async for block in source:
            if len(block) > limit - len(result):
                raise DropError(Exit.NO_MEDIA, "The resource exceeded the metadata size limit.")
            result.extend(block)
    except httpx.TransportError as error:
        raise DropError(Exit.NETWORK, "The metadata transfer was interrupted.") from error
    return bytes(result)
