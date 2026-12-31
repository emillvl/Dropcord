import asyncio
import json
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest

from dropcord.backend_requests import anonymous_endpoint_headers
from dropcord.errors import AuthenticationRequired, BotVerificationRequired, DropError, Exit
from dropcord.extractors import _gallery, _metadata, _video, redacted_exception
from dropcord.model import Kind, Protocol
from dropcord.network import GuestCookies, Http, status_error
from dropcord.router import Router


def test_metadata_lookup_preserves_recoverable_errors_and_split_formats(monkeypatch):
    from yt_dlp import networking
    from yt_dlp.networking.exceptions import HTTPError

    class FixtureDownloader:
        def __init__(self, params):
            assert params["check_formats"] is False
            self.params = dict(params, http_headers={"User-Agent": "Fixture backend"})

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def extract_info(self, url, *, download, process):
            assert not download and process
            with pytest.raises(HTTPError) as rejected:
                self.urlopen(networking.Request(url + "/lookup"))
            assert rejected.value.status == 400
            self.urlopen(url)
            return {
                "id": "1",
                "formats": [
                    {
                        "url": url + "/video.mp4",
                        "protocol": "https",
                        "vcodec": "h264",
                        "acodec": "none",
                    },
                    {
                        "url": url + "/audio.m4a",
                        "protocol": "https",
                        "vcodec": "none",
                        "acodec": "aac",
                    },
                    {
                        "url": url + "/video.m3u8",
                        "protocol": "m3u8_native",
                        "vcodec": "h264",
                        "acodec": "none",
                    },
                    {
                        "url": url + "/audio.m3u8",
                        "protocol": "m3u8_native",
                        "vcodec": "none",
                    },
                ],
            }

    monkeypatch.setattr("yt_dlp.YoutubeDL", FixtureDownloader)
    source = "https://fixture.example/post"

    def fetch(url, method, headers, body):
        assert method == "GET" and body is None
        assert headers["User-Agent"] == "Fixture backend"
        return (
            b"{}",
            url,
            {"Content-Type": "application/json"},
            400 if url.endswith("lookup") else 200,
        )

    items = _video(fetch, source, False)
    assert items[0].kind is Kind.VIDEO
    direct, hls = items[0].candidates
    assert direct.protocol is direct.audio_protocol is Protocol.FILE
    assert direct.audio_url == source + "/audio.m4a" and direct.audio_codec == "aac"
    assert hls.protocol is hls.audio_protocol is Protocol.HLS
    assert hls.audio_url == source + "/audio.m3u8"


def test_x_guest_context_is_restricted_to_one_post():
    source = "https://x.com/example/status/123"
    headers = {
        "authorization": "Bearer fixture-public-app",
        "x-guest-token": "5678",
        "Cookie": "sessionid=private",
    }
    bootstrap = "https://api.x.com/1.1/guest/activate.json"
    assert anonymous_endpoint_headers(source, bootstrap, "POST", headers) == {
        "Authorization": headers["authorization"],
    }
    path = "https://x.com/i/api/graphql/example_lookup/TweetResultByRestId"
    target = path + "?" + urlencode({"variables": json.dumps({"restId": "123"})})
    assert anonymous_endpoint_headers(source, target, "GET", headers) == {
        "Authorization": headers["authorization"],
        "X-Guest-Token": "5678",
    }
    assert anonymous_endpoint_headers(source + "/photo/2", target, "GET", headers) == {
        "Authorization": headers["authorization"],
        "X-Guest-Token": "5678",
    }
    assert not anonymous_endpoint_headers(source, target.replace("123", "124"), "GET", headers)
    assert not anonymous_endpoint_headers(
        source, target.replace("x.com", "unrelated.test"), "GET", headers
    )
    assert not anonymous_endpoint_headers(
        source, target, "GET", headers | {"x-twitter-auth-type": "OAuth2Session"}
    )
    assert not anonymous_endpoint_headers(source, bootstrap, "GET", headers)


@pytest.mark.parametrize("suffix", ("/", "/sent/?invite_code=fixture"))
def test_pinterest_context_ignores_account_cookies_and_other_pins(suffix):
    source = "https://www.pinterest.com/pin/123" + suffix
    path = "https://www.pinterest.com/resource/PinResource/get/"
    target = path + "?" + urlencode({"data": json.dumps({"options": {"id": "123"}})})
    headers = {"X-APP-VERSION": "public-test", "Cookie": "csrftoken=guest; sessionid=private"}
    assert anonymous_endpoint_headers(source, target, "GET", headers) == {
        "x-app-version": "public-test",
    }
    assert (
        anonymous_endpoint_headers(source, target, "GET", headers | {"Cookie": "csrftoken=guest"})[
            "Cookie"
        ]
        == "csrftoken=guest"
    )
    assert not anonymous_endpoint_headers(source, target.replace("123", "124"), "GET", headers)
    assert not anonymous_endpoint_headers(source, target, "POST", headers)
    assert not anonymous_endpoint_headers(source, target.replace("www.", "other."), "GET", headers)
    assert not anonymous_endpoint_headers(
        "https://www.pinterest.com/pin/123/related/", target, "GET", headers
    )


def test_youtube_player_lookup_omits_gate_overrides_and_is_scoped_to_the_video():
    source = "https://www.youtube.com/watch?v=AAAAAAAAAAA"
    target = "https://www.youtube.com/youtubei/v1/player"
    body = {"videoId": "AAAAAAAAAAA", "racyCheckOk": True, "contentCheckOk": True}
    sent = []

    def respond(request):
        assert request.headers["x-youtube-client-name"] == "108"
        assert request.headers["x-youtube-client-version"] == "1.0"
        assert request.headers["x-goog-visitor-id"] == "guest-context"
        assert request.headers["origin"] == "https://www.youtube.com"
        sent.append((json.loads(request.content), request.headers.get("authorization")))
        return httpx.Response(200, stream=httpx.ByteStream(b"{}"))

    async def verify():
        async with Http(transport=httpx.MockTransport(respond)) as client:
            with pytest.raises(DropError, match="outside the supported anonymous lookups"):
                wrong_item = json.dumps(body | {"videoId": "BBBBBBBBBBB"}).encode()
                await _metadata(client, target, "POST", body=wrong_item, source=source)
            await _metadata(
                client,
                target,
                "POST",
                {
                    "Authorization": "Bearer ignored",
                    "X-YouTube-Client-Name": "108",
                    "X-YouTube-Client-Version": "1.0",
                    "X-Goog-Visitor-Id": "guest-context",
                    "Origin": "https://www.youtube.com",
                },
                json.dumps(body).encode(),
                source=source,
            )

    asyncio.run(verify())
    assert sent == [({"videoId": "AAAAAAAAAAA"}, None)]


@pytest.mark.parametrize(
    ("reason", "failure"),
    [
        ("The web client only works when logged-in", AuthenticationRequired),
        ("Sign in to confirm you’re not a bot", BotVerificationRequired),
    ],
)
def test_extractor_login_and_bot_check_are_distinct(monkeypatch, reason, failure):
    from yt_dlp.utils import DownloadError, ExtractorError

    class FixtureDownloader:
        def __init__(self, params):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def extract_info(self, *args, **kwargs):
            detail = ExtractorError(reason, expected=True)
            raise DownloadError(reason, (type(detail), detail, None))

    monkeypatch.setattr("yt_dlp.YoutubeDL", FixtureDownloader)

    with pytest.raises(failure) as outcome:
        _video(None, "https://fixture.example/video", False)
    assert type(outcome.value) is failure
    assert outcome.value.code is Exit.RESTRICTED
    assert reason in outcome.value.detail
    assert reason not in str(outcome.value)


def test_guest_cookie_is_fresh_origin_scoped_and_discarded():
    seen = []

    def respond(request):
        seen.append((request.url.host, request.headers.get("cookie")))
        if request.url.path == "/start":
            return httpx.Response(
                200,
                headers=[
                    ("Set-Cookie", "csrftoken=new-guest; Domain=.fixture.test; Secure; Path=/"),
                    ("Set-Cookie", "sessionid=never-forward; Domain=.fixture.test; Secure; Path=/"),
                ],
            )
        if request.url.path == "/next":
            return httpx.Response(302, headers={"Location": "https://cdn.fixture.test/file"})
        return httpx.Response(200)

    async def verify():
        guest = GuestCookies(("https", "www.fixture.test", 443), frozenset({"csrftoken"}))
        async with Http(transport=httpx.MockTransport(respond), guest=guest) as client:
            async with client.open(
                "https://www.fixture.test/start", headers={"Cookie": "old-session"}
            ):
                pass
            async with client.open("https://www.fixture.test/next"):
                pass
        assert not guest.jar

    asyncio.run(verify())
    assert seen == [
        ("www.fixture.test", None),
        ("www.fixture.test", "csrftoken=new-guest"),
        ("cdn.fixture.test", None),
    ]


def test_guest_api_headers_do_not_follow_redirects():
    seen = []

    def respond(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        return httpx.Response(302, headers={"Location": "https://unrelated.test/file"})

    async def verify():
        async with Http(transport=httpx.MockTransport(respond)) as client:
            async with client.open(
                "https://api.x.com/1.1/guest/activate.json",
                method="POST",
                endpoint_headers={"Authorization": "Bearer fixture"},
            ):
                pytest.fail("an endpoint with guest credentials must not follow redirects")

    with pytest.raises(DropError, match="redirected"):
        asyncio.run(verify())
    assert seen == [("api.x.com", "Bearer fixture")]


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, Exit.RESTRICTED),
        (403, Exit.RESTRICTED),
        (410, Exit.EXPIRED),
        (429, Exit.RATE_LIMITED),
        (502, Exit.NETWORK),
    ],
)
def test_http_status_classification_without_an_authentication_challenge(status, expected):
    response = httpx.Response(status, request=httpx.Request("GET", "https://fixture.test/post"))
    error = status_error(response)
    assert error.code is expected
    assert not isinstance(error, AuthenticationRequired)


def test_http_authentication_challenge_is_distinct_from_a_bare_401():
    response = httpx.Response(
        401,
        request=httpx.Request("GET", "https://fixture.test/post"),
        headers={"WWW-Authenticate": 'Bearer realm="fixture"'},
    )
    assert isinstance(status_error(response), AuthenticationRequired)


@pytest.mark.parametrize(
    ("url", "html"),
    [
        (
            "https://www.reddit.com/comments/example",
            b'<form><input name="js_challenge"><input name="jsc_token"></form>',
        ),
        (
            "https://vimeo.com/123",
            b'<h1>Verify to continue</h1><script src="https://challenges.cloudflare.com/challenge-platform/test"></script>',
        ),
    ],
)
def test_http_200_verification_stops_before_backend_requests(url, html):
    def respond(_request):
        return httpx.Response(
            200, headers={"content-type": "text/html"}, stream=httpx.ByteStream(html)
        )

    async def verify():
        async with Http(transport=httpx.MockTransport(respond)) as client:
            with pytest.raises(BotVerificationRequired):
                _ = [choice async for choice in Router(client, False).resolve(url)]
            assert client.requests == 1

    asyncio.run(verify())


def test_reddit_extractor_preserves_post_gallery_manifest_and_external_link():
    source = "https://www.reddit.com/r/fixture/comments/example/"
    native = "https://v.redd.it/clip/DASHPlaylist.mpd"
    external = "https://media.example.org/download.mp4"
    post = {
        "id": "example",
        "created_utc": 1,
        "title": "Fixture",
        "is_video": False,
        "is_self": False,
    }

    def extract(metadata):
        def fetch(url, method, _headers, body):
            assert method == "GET" and body is None and "/comments/example/.json" in url
            wrapped = [
                {"data": {"children": [{"data": post | metadata}]}},
                {"data": {"children": []}},
            ]
            return json.dumps(wrapped).encode(), url, {"Content-Type": "application/json"}, 200

        return _gallery(fetch, source, False)

    gallery = extract(
        {
            "url": "https://www.reddit.com/gallery/example",
            "gallery_data": {"items": [{"media_id": "second"}, {"media_id": "first"}]},
            "media_metadata": {
                key: {
                    "id": key,
                    "status": "valid",
                    "s": {"u": f"https://preview.redd.it/{key}.png"},
                }
                for key in ("first", "second")
            },
        }
    )
    assert gallery and gallery.collection
    assert [item.candidates[0].url for item in gallery.items] == [
        "https://i.redd.it/second.png",
        "https://i.redd.it/first.png",
    ]
    video = extract(
        {
            "url": "https://v.redd.it/clip",
            "is_video": True,
            "secure_media": {"reddit_video": {"dash_url": native}},
        }
    )
    assert video and video.items[0].candidates[0].protocol is Protocol.DASH
    linked = extract({"url": external})
    assert linked and linked.linked_media == external and not linked.items


def test_instagram_post_preserves_stills_and_video_in_source_order(monkeypatch):
    from yt_dlp.extractor.instagram import InstagramIE

    cdn = "https://scontent.cdninstagram.com/"

    def photo(pk, name):
        return {
            "pk": pk,
            "media_type": 1,
            "original_width": 1080,
            "original_height": 1350,
            "image_versions2": {
                "candidates": [
                    {"url": cdn + name + ".jpg?stp=e35_s640x640"},
                    {"url": cdn + name + ".jpg?stp=e35"},
                    {"url": cdn + "crop.jpg?stp=e35_p720x720", "width": 720, "height": 720},
                    {"url": "https://unrelated.test/image.jpg", "width": 4000, "height": 4000},
                ],
            },
        }

    first = photo(11, "first")
    last = photo(13, "last")
    clip = {
        "pk": 12,
        "media_type": 2,
        "has_audio": False,
        "video_codec": "h264",
        "video_versions": [{"id": "source", "url": cdn + "clip.mp4", "width": 480, "height": 640}],
        "image_versions2": {"candidates": [{"url": cdn + "poster.jpg"}]},
    }

    def run(product, path="p", collection=True):
        def extract(self, _url):
            return self._extract_product(product, video_id="Example", get_comments=False)

        def fetch(*args):
            pytest.fail("Unexpected network request during Instagram fixture extraction")

        monkeypatch.setattr(InstagramIE, "_real_initialize", lambda self: None)
        monkeypatch.setattr(InstagramIE, "_real_extract", extract)
        return _video(fetch, f"https://www.instagram.com/{path}/Example/", collection)

    images = run({"pk": 21, "media_type": 8, "carousel_media": [first, last]})
    assert [item.kind for item in images] == [Kind.IMAGE, Kind.IMAGE]
    mixed = run({"pk": 22, "media_type": 8, "carousel_media": [first, clip, last]})
    assert [item.kind for item in mixed] == [Kind.IMAGE, Kind.VIDEO, Kind.IMAGE]
    assert len({item.id for item in mixed}) == 3
    assert [item.candidates[0].url for item in mixed] == [
        cdn + "first.jpg?stp=e35",
        cdn + "clip.mp4",
        cdn + "last.jpg?stp=e35",
    ]
    assert len(mixed[0].candidates) == 1
    still = run(first)[0].candidates[0]
    assert (still.width, still.height) == (1080, 1350)
    assert run(clip)[0].kind is Kind.VIDEO
    assert run(clip, "reel", False)[0].candidates[0].url == cdn + "clip.mp4"
    with pytest.raises(DropError, match="downloads are disabled"):
        run({"pk": 22, "carousel_media": [first, clip | {"downloadable": False}]})


def test_pinterest_extractor_preserves_original_formats_and_pin_item_order():
    source = "https://www.pinterest.com/pin/123/sent/?invite_code=fixture"
    image = "https://i.pinimg.com/originals/"
    manifest = "https://v1.pinimg.com/videos/fixture.m3u8"

    def extract(metadata):
        def fetch(url, method, headers, body):
            assert method == "GET" and body is None
            parsed = urlsplit(url)
            assert parsed.path == "/resource/PinResource/get/"
            assert json.loads(parse_qs(parsed.query)["data"][0])["options"]["id"] == "123"
            scoped = anonymous_endpoint_headers(source, url, method, headers)
            assert "x-pinterest-pws-handler" in scoped
            pin = {"id": "123"} | metadata
            record = {"resource_response": {"status": "success", "data": pin}}
            return json.dumps(record).encode(), url, {"Content-Type": "application/json"}, 200

        return _gallery(fetch, source, False)

    animated = extract({"images": {"orig": {"url": image + "animation.gif", "width": 960}}})
    assert animated and animated.items[0].candidates[0].url == image + "animation.gif"
    assert animated.items[0].candidates[0].width == 960
    video = extract(
        {
            "is_video": True,
            "images": {"orig": {"url": image + "poster.jpg"}},
            "videos": {"video_list": {"V_HLSV4": {"url": manifest}}},
        }
    )
    assert video and video.items[0].kind is Kind.VIDEO
    assert video.items[0].candidates[0].protocol is Protocol.HLS
    assert video.items[0].candidates[0].url == manifest
    assert extract({"is_video": True, "images": {"orig": {"url": image + "poster.jpg"}}}) is None
    carousel = extract(
        {
            "images": {"orig": {"url": image + "cover.jpg"}},
            "carousel_data": {
                "carousel_slots": [
                    {
                        "id": key,
                        "images": {"736x": {"url": f"https://i.pinimg.com/736x/{key}.jpg"}},
                    }
                    for key in ("second", "first", "second")
                ]
            },
        }
    )
    assert carousel and carousel.collection
    assert [item.candidates[0].url for item in carousel.items] == [
        image + "second.jpg",
        image + "first.jpg",
        image + "second.jpg",
    ]
    with pytest.raises(DropError, match="ineligible for download"):
        extract(
            {
                "is_eligible_for_video_download": False,
                "videos": {"video_list": {"V_HLSV4": {"url": manifest}}},
            }
        )


def test_extractor_diagnostics_keep_the_cause_and_redact_credentials():
    error = RuntimeError(
        "HTTP 400 on https://fixture.test/?signature=private "
        "Authorization: Bearer fake-secret cookie='session-value' "
        "csrftoken=guest-value x-guest-token=123abc. Use --cookies-from-browser."
    )
    message = redacted_exception(error)
    assert "RuntimeError" in message and "HTTP 400" in message
    for sensitive in (
        "private",
        "fake-secret",
        "session-value",
        "guest-value",
        "123abc",
        "cookies-from-browser",
    ):
        assert sensitive not in message
