import io
import json
import socket
import struct
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from PIL import Image

LICENSE = '<link rel="license" href="https://creativecommons.org/publicdomain/zero/1.0/">'
PEERTUBE_ID = "123456789abcdefghijklm"
LARGE_WAV_BYTES = 2 * 1024**3 + 1024**2


def wav_header(size: int) -> bytes:
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        size + 36,
        b"WAVE",
        b"fmt ",
        16,
        1,
        2,
        48000,
        192000,
        4,
        16,
        b"data",
        size,
    )


def image_bytes(width: int, height: int, format_name="PNG") -> bytes:
    output = io.BytesIO()
    with Image.new(
        "RGBA" if format_name == "PNG" else "RGB", (width, height), (72, 123, 34)
    ) as image:
        image.save(output, format_name)
    return output.getvalue()


@dataclass
class Fixture:
    base: str = ""
    counts: Counter = field(default_factory=Counter)
    seen: list = field(default_factory=list)
    png: bytes = field(default_factory=lambda: image_bytes(64, 64))
    large_png: bytes = field(default_factory=lambda: image_bytes(128, 128))
    bmp: bytes = field(default_factory=lambda: image_bytes(1024, 768, "BMP"))
    bmp_large: bytes = field(default_factory=lambda: image_bytes(3072, 3072, "BMP"))
    media_dir: Path | None = None
    video: bytes | None = None
    active: int = 0
    peak: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def network_origin(self):
        return "http", "127.0.0.1", urlsplit(self.base).port


@pytest.fixture
def server():
    fixture = Fixture()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_HEAD(self):
            self.serve()

        def do_GET(self):
            self.serve()

        def log_message(self, *args):
            pass

        def respond(
            self,
            data: bytes,
            mime="application/octet-stream",
            status=200,
            *,
            headers=None,
            with_length=True,
            range_ok=True,
        ):
            fields = dict(headers or {})
            range_header = self.headers.get("Range", "")
            if self.command == "GET" and range_ok and range_header and status == 200:
                first, _, last = range_header.removeprefix("bytes=").partition("-")
                start = int(first)
                end = min(int(last), len(data) - 1) if last else len(data) - 1
                if start > end:
                    return self.respond(b"", "text/plain", 416)
                fields["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
                data = data[start : end + 1]
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", mime)
            if with_length:
                self.send_header("Content-Length", str(len(data)))
            else:
                self.send_header("Connection", "close")
                self.close_connection = True
            for key, val in fields.items():
                self.send_header(key, val)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def html(self, value: str):
            return self.respond(value.encode("utf-8"), "text/html; charset=utf-8", range_ok=False)

        def serve(self):
            path = urlsplit(self.path).path
            with fixture.lock:
                fixture.counts[(self.command, path)] += 1
                fixture.seen.append(
                    (
                        self.command,
                        self.path,
                        self.headers.get("Range"),
                        self.headers.get("If-Range"),
                    )
                )
            try:
                self.route(path)
            except (ConnectionError, OSError):
                pass

        def route(self, path: str):
            if path in {"/over-2g.wav", "/stall.wav"}:
                size = LARGE_WAV_BYTES if path == "/over-2g.wav" else 256 * 1024**2
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(size + 44))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(wav_header(size))
                    block = bytes(1024 * 1024)
                    for _ in range(size // len(block)):
                        self.wfile.write(block)
                        if path == "/stall.wav":
                            time.sleep(0.12)
                return
            if path in {
                "/img",
                "/image.png",
                "/logo.png",
                "/wrong-mime",
                "/unknown-length.png",
                "/head-fails",
            }:
                if path == "/head-fails" and self.command == "HEAD":
                    return self.respond(b"", "text/plain", 405)
                mimetype = "text/plain" if path == "/wrong-mime" else "image/png"
                return self.respond(
                    fixture.png, mimetype, with_length=path != "/unknown-length.png"
                )
            if path == "/photo-big.png":
                return self.respond(fixture.large_png, "image/png")
            if path == "/medium.bmp":
                return self.respond(fixture.bmp, "image/bmp")
            if path == "/large.bmp":
                return self.respond(fixture.bmp_large, "image/bmp")
            if path == "/signed":
                if self.path.partition("?")[2] != "media=a%2Fb%2Bc&g=1&g=two==&bang=!X!":
                    return self.respond(b"wrong signature", "text/plain", 403)
                return self.respond(
                    fixture.png,
                    headers={
                        "Content-Disposition": "attachment; filename*=UTF-8''%C3%87i%C3%A7ek.png"
                    },
                )
            if path in {"/redirect", "/cycle", "/private-redirect"}:
                target = {
                    "/redirect": "/img",
                    "/cycle": "/cycle",
                    "/private-redirect": "http://127.0.0.1:1/img",
                }[path]
                return self.respond(b"", status=302, headers={"Location": target})
            if path == "/bad.png":
                return self.respond(fixture.png[:40], "image/png")
            if path == "/fake.png":
                return self.respond(b'{"error":"unavailable"}', "image/png")
            if path == "/huge-page":
                return self.html("<!doctype html>" + "a" * (3 * 1024 * 1024))
            if path == "/rate":
                return self.respond(b"wait", "text/plain", 429, headers={"Retry-After": "9"})
            if path == "/forbidden":
                return self.respond(b"forbidden", "text/plain", 403)
            if path == "/timeout":
                time.sleep(0.4)
                return self.respond(fixture.png, "image/png")
            if path in {"/resume.bmp", "/truncated.bmp", "/restart.bmp"}:
                tag = '"fixture-resource"'
                if (
                    self.command == "HEAD"
                    or self.headers.get("If-Range") == tag
                    and path == "/resume.bmp"
                ):
                    return self.respond(fixture.bmp, "image/bmp", headers={"ETag": tag})
                if path == "/restart.bmp" and self.headers.get("If-Range") == tag:
                    return self.respond(
                        fixture.bmp, "image/bmp", headers={"ETag": '"new"'}, range_ok=False
                    )
                self.send_response(200)
                self.send_header("Content-Type", "image/bmp")
                self.send_header("Content-Length", str(len(fixture.bmp)))
                if path != "/truncated.bmp":
                    self.send_header("ETag", tag)
                self.end_headers()
                self.wfile.write(fixture.bmp[:196608])
                self.wfile.flush()
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_WR)
                return
            if path.startswith("/slow/"):
                with fixture.lock:
                    fixture.active += 1
                    fixture.peak = max(fixture.peak, fixture.active)
                try:
                    time.sleep(0.2)
                    return self.respond(fixture.png, "image/png")
                finally:
                    with fixture.lock:
                        fixture.active -= 1
            if path in {"/gallery", "/gallery/partial", "/gallery/concurrent", "/gallery/mixed"}:
                links = {
                    "/gallery": '<nav><img src="/logo.png"></nav><figure><picture><source srcset="/photo-big.png 128w"><img src="/img" width="64"></picture></figure><figure><img src="/image.png"></figure>',
                    "/gallery/partial": '<figure><img src="/img"></figure><figure><img src="/bad.png"></figure>',
                    "/gallery/concurrent": '<figure><img src="/slow/1"></figure><figure><img src="/slow/2"></figure><figure><img src="/slow/3"></figure>',
                    "/gallery/mixed": '<figure><img src="/img"></figure><figure><video src="/clip.mp4"></video></figure>',
                }[path]
                return self.html(
                    f"<!doctype html>{LICENSE}<title>Fixture gallery</title><main data-gallery>{links}</main>"
                )
            if path == "/obscure/post":
                return self.html(
                    '<!doctype html><title>Original photo</title><main><aside><img src="/logo.png"></aside><script type="application/ld+json">{bad json</script><a href="../img" download="Original.png">Save</a></main>'
                )
            if path == "/structured":
                metadata = json.dumps(
                    {
                        "@type": "ImageObject",
                        "contentUrl": "/img",
                        "width": 64,
                        "license": "https://creativecommons.org/licenses/by/4.0/",
                    }
                )
                return self.html(
                    f'<!doctype html><main><script type="application/ld+json">{metadata}</script></main>'
                )
            if path == "/ambiguous":
                return self.html(
                    f'<!doctype html>{LICENSE}<main><img src="/img"><img src="/photo-big.png"></main>'
                )
            if path == "/play-only":
                return self.html(
                    '<!doctype html><meta property="og:video" content="/clip.mp4"><video src="/clip.mp4"></video>'
                )
            if path == "/disabled":
                return self.html(
                    f'<!doctype html>{LICENSE}<video controlslist="nodownload" src="/clip.mp4"></video>'
                )
            if path == "/video/clip" or path.startswith("/reel/"):
                return self.html(
                    f'<!doctype html>{LICENSE}<meta property="og:image" content="/logo.png"><main><video src="/clip.mp4"></video><aside><video src="/other.mp4"></video></aside></main>'
                )
            if path == "/top-level-embed":
                return self.html(
                    f'<!doctype html>{LICENSE}<main><iframe src="/video/clip"></iframe></main>'
                )
            if path == "/dynamic":
                return self.html(
                    f'<!doctype html>{LICENSE}<main></main><script src="/render.js"></script>'
                )
            if path == "/render.js":
                return self.respond(
                    b'const link=document.createElement("a");link.href="/img";link.download="Rendered.png";link.textContent="Save";document.querySelector("main").append(link)',
                    "application/javascript",
                )
            if path == "/protected.m3u8":
                return self.respond(
                    b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="/key"\n#EXTINF:1,\n/blocked.ts\n#EXT-X-ENDLIST\n',
                    "application/vnd.apple.mpegurl",
                )
            if path == "/protected.mpd":
                return self.respond(
                    b'<MPD type="static"><Period><AdaptationSet><ContentProtection /></AdaptationSet></Period></MPD>',
                    "application/dash+xml",
                )
            if path in {"/w/" + PEERTUBE_ID, "/api/v1/videos/" + PEERTUBE_ID}:
                if self.path.startswith("/w/"):
                    return self.html("<!doctype html><title>PeerTube fixture</title>")
                record = {
                    "shortUUID": PEERTUBE_ID,
                    "downloadEnabled": True,
                    "privacy": {"id": 1},
                    "name": "Owned clip",
                    "files": [{"fileDownloadUrl": "/clip.mp4", "height": 96}],
                }
                return self.respond(json.dumps(record).encode(), "application/json")
            if path == "/clip.mp4" and fixture.video is not None:
                return self.respond(fixture.video, "video/mp4")
            if path.startswith("/stream/") and fixture.media_dir:
                leaf = path.rsplit("/", 1)[-1]
                resource = fixture.media_dir / leaf
                if resource.is_file():
                    mime = {
                        ".m3u8": "application/vnd.apple.mpegurl",
                        ".mpd": "application/dash+xml",
                    }.get(resource.suffix, "application/octet-stream")
                    return self.respond(resource.read_bytes(), mime)
            return self.respond(b"not found", "text/plain", 404)

    listener = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fixture.base = f"http://127.0.0.1:{listener.server_port}"
    thread = threading.Thread(
        target=listener.serve_forever, daemon=True, kwargs={"poll_interval": 0.02}
    )
    thread.start()
    try:
        yield fixture
    finally:
        listener.shutdown()
        listener.server_close()
        thread.join(timeout=3)
