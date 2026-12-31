import asyncio
import io
import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from conftest import PEERTUBE_ID

from dropcord import app, router, storage, transfer
from dropcord.cli import parse
from dropcord.errors import DropError, Exit
from dropcord.media import Media, tool
from dropcord.model import Candidate, Item, Kind, Resolution
from dropcord.network import AddressPolicy, Http
from dropcord.streams import dash, hls
from dropcord.terminal import DownloadProgress


class FakeClipboard:
    def __init__(self):
        self.paths = []
        self.writes = []
        self.reads = 0
        self.text = "https://source-a.example/"

    @contextmanager
    def references(self):
        self.reads += 1
        yield self.paths

    def publish(self, files, bitmap):
        self.paths = files
        self.writes.append((files, bitmap))
        self.text = ""
        return bool(bitmap)


@pytest.fixture
def invoke(monkeypatch, tmp_path, server):
    clipboard = FakeClipboard()
    monkeypatch.setattr(app, "Clipboard", lambda: clipboard)
    root = tmp_path / "cache"
    out = tmp_path / "out"

    def run(path, *flags):
        command = parse([f"{server.base}{path}", *flags])
        try:
            return app.run_at(command, root, fixture=server.network_origin)
        except DropError as error:
            return error.code

    return run, out, root, clipboard


@pytest.mark.parametrize(
    "path", ["/img", "/redirect", "/wrong-mime", "/unknown-length.png", "/head-fails"]
)
def test_direct(invoke, server, path):
    run, out, _, clipboard = invoke
    assert run(path, "--out", str(out)) == 0
    assert next(out.iterdir()).read_bytes() == server.png
    assert clipboard.text.endswith("source-a.example/")


def test_info_is_bounded_without_clipboard_or_cache(invoke, server, capsys):
    run, out, root, clipboard = invoke
    assert run("/head-fails", "--info") == 0
    assert any(row[0] == "GET" and row[2] for row in server.seen)
    assert "64×64" in capsys.readouterr().out
    assert not root.exists() and not out.exists()
    assert not clipboard.writes and clipboard.reads == 0
    assert run("/obscure/post", "--info") == 0
    assert server.counts["GET", "/img"] == 0


def test_signed_query_and_unicode_collision(invoke, server):
    run, out, _, _ = invoke
    path = "/signed?media=a%2Fb%2Bc&g=1&g=two==&bang=!X!#excluded-on-wire"
    assert run(path, "--out", str(out)) == 0
    assert run(path, "--out", str(out)) == 0
    assert {f.name for f in out.iterdir()} == {"Çiçek.png", "Çiçek (2).png"}
    assert all(f.read_bytes() == server.png for f in out.iterdir())
    assert all("#" not in request[1] for request in server.seen)


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("/bad.png", Exit.INVALID_MEDIA),
        ("/fake.png", Exit.INVALID_MEDIA),
        ("/forbidden", Exit.RESTRICTED),
        ("/rate", Exit.RATE_LIMITED),
        ("/cycle", Exit.NETWORK),
        ("/truncated.bmp", Exit.NETWORK),
        ("/huge-page", Exit.NO_MEDIA),
        ("/play-only", Exit.NO_MEDIA),
        ("/ambiguous", Exit.NO_MEDIA),
        ("/disabled", Exit.RESTRICTED),
        ("/private-redirect", Exit.RESTRICTED),
    ],
)
def test_no_false_success(invoke, path, code):
    run, out, _, _ = invoke
    assert run(path, "--out", str(out)) == code
    assert not out.exists()


def test_storage_exhaustion_leaves_no_destination(invoke, monkeypatch):
    def full(*_args):
        raise DropError(Exit.STORAGE, "fixture out of space")

    monkeypatch.setattr(transfer, "enough_space", full)
    run, out, _, _ = invoke
    assert run("/img", "--out", str(out)) == Exit.STORAGE
    assert not out.exists()


def test_timeout(server):
    async def fetch():
        async with Http(fixture=server.network_origin, timeout=0.05) as http:
            async with http.open(server.base + "/timeout", tries=1):
                assert False

    with pytest.raises(DropError) as captured:
        asyncio.run(fetch())
    assert captured.value.code is Exit.NETWORK


@pytest.mark.parametrize("path", ["/resume.bmp", "/restart.bmp"])
def test_resume_or_restart(invoke, server, path):
    run, out, _, _ = invoke
    assert run(path, "--out", str(out)) == 0
    assert next(out.iterdir()).read_bytes() == server.bmp
    assert any(
        header == '"fixture-resource"' and value.startswith("bytes=196608-")
        for _, _, value, header in server.seen
        if header
    )


def test_authorized_html_and_collection(invoke, server):
    run, out, _, _ = invoke
    assert run("/gallery", "--out", str(out)) == 0
    names = {path.name for path in out.iterdir()}
    assert names == {"Fixture gallery.png", "Fixture gallery (2).png"}
    assert (out / "Fixture gallery.png").read_bytes() == server.large_png
    assert (out / "Fixture gallery (2).png").read_bytes() == server.png
    assert server.counts["GET", "/img"] == 0
    assert server.counts["GET", "/logo.png"] == 0
    assert run("/obscure/post", "--out", str(out)) == 0
    assert (out / "Original.png").read_bytes() == server.png
    assert run("/structured", "--out", str(out)) == 0


def test_collection_order_and_clipboard_transaction(invoke, server):
    if sys.platform != "win32":
        pytest.skip("Win32 application routing")
    run, out, _, clipboard = invoke
    assert run("/gallery/partial", "--copy") == Exit.PARTIAL
    assert not clipboard.paths and not clipboard.writes
    assert clipboard.text.endswith("source-a.example/")
    assert run("/gallery", "--copy") == 0
    assert len(clipboard.paths) == 2
    assert [file.read_bytes() for file in clipboard.paths] == [server.large_png, server.png]
    assert not out.exists()
    assert run("/gallery/partial", "--out", str(out)) == Exit.PARTIAL
    assert len(list(out.iterdir())) == 1


def test_concurrent_collection(invoke, server):
    run, out, _, _ = invoke
    assert run("/gallery/concurrent", "--out", str(out)) == 0
    assert 2 <= server.peak <= 3
    assert len(list(out.iterdir())) == 3


def test_retry_after_first_extractor_empty(invoke, server, monkeypatch):
    run, out, _, _ = invoke
    calls = []

    async def extract(engine, url, page, _http):
        calls.append(engine)
        return (
            None if len(calls) == 1 else Resolution(engine, url, url, page.items, page.collection)
        )

    monkeypatch.setattr(router, "extract", extract)
    monkeypatch.setattr(router, "extractable_post", lambda *_args: True)
    assert run("/obscure/post", "--out", str(out)) == 0
    assert len(calls) == 2
    assert next(out.iterdir()).read_bytes() == server.png


def test_anonymous_download_ignores_legacy_bearer_file(invoke, server):
    run, out, root, _ = invoke
    config = root / "state" / "session.toml"
    config.parent.mkdir(parents=True)
    config.write_text('bearer_token = "legacy-fixture"')
    assert run("/img", "--out", str(out)) == 0
    assert next(out.iterdir()).read_bytes() == server.png
    assert config.read_text() == 'bearer_token = "legacy-fixture"'


@pytest.fixture
def movie(tmp_path, server):
    if sys.platform != "win32":
        pytest.skip("The bundled tools run on Windows")
    path = tmp_path / "fixture.mp4"
    asyncio.run(
        tool(
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x96:rate=12",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-t",
            "1.5",
            "-c:v",
            "libopenh264",
            "-c:a",
            "aac",
            str(path),
        )
    )
    server.video = path.read_bytes()
    server.media_dir = tmp_path
    return path


def test_video_and_peertube(invoke, server, movie):
    run, out, _, _ = invoke
    for path in (
        "/clip.mp4",
        "/video/clip",
        "/top-level-embed",
        "/reel/owned",
        "/w/" + PEERTUBE_ID,
    ):
        assert run(path, "--out", str(out)) == 0
    assert all(
        file.suffix == ".mp4" and file.read_bytes() == server.video for file in out.iterdir()
    )
    assert server.counts["GET", "/logo.png"] == 0
    assert server.counts["GET", "/other.mp4"] == 0
    assert server.counts["GET", "/api/v1/videos/" + PEERTUBE_ID] == 1


def test_page_without_a_download_link_still_runs_dedicated_video_extraction(
    invoke, server, movie, monkeypatch
):
    from dropcord.model import Candidate, Item

    run, out, _, _ = invoke
    calls = []

    async def extract(engine, url, page, _http):
        calls.append(engine)
        assert not page.permitted
        return Resolution(
            engine,
            url,
            url,
            [Item("clip", [Candidate(server.base + "/clip.mp4", kind=Kind.VIDEO)], Kind.VIDEO)],
        )

    monkeypatch.setattr(router, "extract", extract)
    assert run("/play-only", "--out", str(out)) == 0
    assert calls == ["yt-dlp"]
    assert next(out.iterdir()).read_bytes() == server.video


def test_mixed_collection_requires_save(invoke, server, movie):
    run, out, _, clipboard = invoke
    assert run("/gallery/mixed", "--copy") == Exit.CLIPBOARD
    assert not clipboard.writes
    assert clipboard.text.endswith("source-a.example/")
    assert not out.exists()
    assert run("/gallery/mixed", "--out", str(out)) == 0
    assert (out / "Fixture gallery.png").read_bytes() == server.png
    assert (out / "Fixture gallery.mp4").read_bytes() == server.video


def test_video_copy_reports_error_without_changing_clipboard_or_saving(
    invoke, server, movie, monkeypatch
):
    _, out, root, clipboard = invoke

    def destination(_kind):
        pytest.fail("Video --copy must not enter destination handling")

    monkeypatch.setattr(app, "media_folder", destination)
    command = parse([server.base + "/clip.mp4", "--copy"])
    with pytest.raises(DropError) as failure:
        app.run_at(command, root, fixture=server.network_origin)
    assert failure.value.code == Exit.CLIPBOARD
    assert str(failure.value) == "Can't copy videos to the clipboard."
    assert clipboard.text.endswith("source-a.example/")
    assert not clipboard.writes
    assert not out.exists()
    assert not list((root / "cache/clipboard").iterdir())


def test_download_progress_finishes_before_processing_uses_the_terminal(monkeypatch, tmp_path):
    class Transfer:
        def __init__(self, _http, path, progress=None):
            self.path = path
            self.progress = progress

        async def fetch(self, *_):
            if self.progress:
                self.progress(100, 100)
            return self.path

    async def validate(_path, kind):
        return Media(kind, "mkv", audio_codec="aac")

    async def mux(_video, _audio, output):
        return output

    terminal = io.StringIO()
    option = Candidate(
        "https://fixture.example/video.mp4",
        Kind.VIDEO,
        audio_url="https://fixture.example/audio.m4a",
    )
    with monkeypatch.context() as patch:
        patch.delenv("DROPCORD_DIAGNOSTICS", raising=False)
        patch.setattr(sys, "stdout", terminal)
        patch.setattr(app, "Transfer", Transfer)
        patch.setattr(app, "validate", validate)
        patch.setattr(app, "mux", mux)
        asyncio.run(
            app._prepare(
                None,
                Item("1", [option], Kind.VIDEO),
                SimpleNamespace(directory=tmp_path),
                None,
                DownloadProgress(terminal),
            )
        )
    lines = [row.strip() for row in terminal.getvalue().splitlines() if row.strip()]
    assert lines == ["Downloading 100%", "Combining video and audio..."]


def test_dynamic_page(invoke, server):
    if sys.platform != "win32":
        pytest.skip("The packaged Chromium binary runs on Windows")
    run, out, _, _ = invoke
    assert run("/dynamic", "--out", str(out)) == 0
    assert (out / "Rendered.png").read_bytes() == server.png
    assert server.counts["GET", "/render.js"] == 1


@pytest.mark.parametrize("path", ["/protected.mpd", "/protected.m3u8"])
def test_protected_manifests(invoke, server, path):
    run, out, _, _ = invoke
    assert run(path, "--out", str(out)) == Exit.RESTRICTED
    assert server.counts["GET", "/key"] == server.counts["GET", "/blocked.ts"] == 0


@pytest.mark.parametrize("extension", ["m3u8", "mpd"])
def test_stream_remux(invoke, server, movie, extension):
    manifest = movie.parent / ("test." + extension)
    args = (
        ("-f", "hls", "-hls_time", "1", "-hls_list_size", "0")
        if extension == "m3u8"
        else ("-f", "dash", "-seg_duration", "1")
    )
    asyncio.run(
        tool(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(movie),
            "-map",
            "0",
            "-c",
            "copy",
            *args,
            manifest.name,
            cwd=manifest.parent,
        )
    )
    run, out, _, _ = invoke
    assert run("/stream/" + manifest.name, "--info") == 0
    assert not out.exists()
    assert all(
        method != "GET" or not path.endswith((".ts", ".m4s")) for method, path in server.counts
    )
    assert run("/stream/" + manifest.name, "--out", str(out)) == 0
    clip = next(out.iterdir())
    from dropcord.media import validate

    observed = asyncio.run(validate(clip, Kind.VIDEO))
    assert observed.video_codec == "h264" and observed.audio_codec == "aac"
    assert observed.height == 96 and 1.4 <= observed.duration <= 1.7


def test_hls_video_with_separate_progressive_audio(invoke, server, movie, monkeypatch):
    from dropcord.media import validate
    from dropcord.model import Candidate, Item, Protocol

    async def make_tracks():
        await tool(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(movie),
            "-map",
            "0:v:0",
            "-c",
            "copy",
            "-f",
            "hls",
            "video.m3u8",
            cwd=movie.parent,
        )
        await tool(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(movie),
            "-map",
            "0:a:0",
            "-c",
            "copy",
            "audio.m4a",
            cwd=movie.parent,
        )

    asyncio.run(make_tracks())

    async def extract(engine, url, _page, _http):
        option = Candidate(
            server.base + "/stream/video.m3u8",
            Kind.VIDEO,
            Protocol.HLS,
            audio_url=server.base + "/stream/audio.m4a",
        )
        return Resolution(engine, url, url, [Item("clip", [option], Kind.VIDEO)])

    monkeypatch.setattr(router, "extract", extract)
    run, out, _, _ = invoke
    assert run("/play-only", "--out", str(out)) == 0
    observed = asyncio.run(validate(next(out.iterdir()), Kind.VIDEO))
    assert observed.video_codec == "h264" and observed.audio_codec == "aac"


def test_name_and_policy(tmp_path):
    assert storage.safe_name("CON.txt", "png") == "_CON.png"
    assert storage.safe_name("..\\..\\foo.exe", "mp4") == "_.._foo.mp4"
    with pytest.raises(DropError):
        storage.output_directory(tmp_path / "cache" / "out", tmp_path / "cache")
    policy = AddressPolicy()
    for address in ("127.0.0.1", "::1", "10.0.0.1", "169.254.169.254", "::ffff:127.0.0.1"):
        assert not policy.permitted(address, "example.test", 80)


def test_stream_budgets():
    from dropcord.model import Candidate

    base = "https://example.org/playlist"
    with pytest.raises(DropError):
        hls(base, b"#EXTM3U\n#EXTINF:1,\nsegment.ts\n", Candidate(base))
    with pytest.raises(DropError):
        dash(
            base,
            b'<!DOCTYPE x [<!ENTITY data SYSTEM "file:///C:/private">]><MPD>&data;</MPD>',
            Candidate(base),
        )
