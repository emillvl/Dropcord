import json
import re
from collections.abc import Awaitable, Callable
from urllib.parse import quote, unquote, urlsplit

from bs4 import BeautifulSoup

from .discovery import candidate, open_license
from .errors import DropError, Exit
from .model import Item, Kind, Resolution, integer, number, text
from .network import Http


def under(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").rstrip(".").lower()


def form(url: str) -> tuple[bool, bool]:
    """Return whether the URL scopes a single video or an explicit collection."""
    host = host_of(url)
    path = urlsplit(url).path.rstrip("/").casefold()
    single = (
        under(host, "instagram.com")
        and bool(re.match(r"^/reels?/[^/]+$", path))
        or under(host, "youtube.com")
        and (path == "/watch" or path.startswith(("/shorts/", "/embed/")))
        or under(host, "youtu.be")
        or under(host, "tiktok.com")
        and "/video/" in path
        or under(host, "vimeo.com")
        and bool(re.search(r"/\d+$", path))
        or bool(re.fullmatch(r"/(?:w|videos/watch)/[a-z0-9-]{22,36}", path))
    )
    collection = (
        bool(re.search(r"/(?:gallery|playlist|album|carousel)(?:/|$)", path)) and not single
    )
    return single, collection


def extractable_post(url: str, permitted: bool) -> bool:
    host = host_of(url)
    path = urlsplit(url).path.rstrip("/").casefold()
    if not permitted:
        return False
    if under(host, "youtube.com") or under(host, "youtu.be"):
        return False  # Playback extraction is not an authorized download interface.
    patterns = {
        "instagram.com": r"/(?:p|reel|reels|tv)/[^/]+",
        "tiktok.com": r"/@[^/]+/(?:video|photo)/\d+",
        "x.com": r"/[^/]+/status/\d+(?:/.*)?",
        "twitter.com": r"/[^/]+/status/\d+(?:/.*)?",
        "pinterest.com": r"/pin/[^/]+",
        "reddit.com": r"/(?:r/[^/]+/comments|gallery)/[a-z0-9]+(?:/.*)?",
        "facebook.com": r"/(?:reel/\d+|watch|[^/]+/videos/\d+)",
        "vimeo.com": r"/(?:video/)?\d+",
        "twitch.tv": r"/(?:videos/\d+|[^/]+/clip/[^/]+)",
        "dailymotion.com": r"/video/[^/]+",
        "tumblr.com": r"/(?:post/\d+|[^/]+/\d+)(?:/.*)?",
        "flickr.com": r"/photos/[^/]+/\d+(?:/.*)?",
    }
    pattern = next((pattern for domain, pattern in patterns.items() if under(host, domain)), None)
    if pattern:
        return bool(re.fullmatch(pattern, path))
    return form(url)[0] or bool(re.search(r"/(?:video|watch|embed|posts?)/[^/]+$", path))


async def _json(http: Http, endpoint: str) -> dict:
    _, data = await http.metadata(endpoint)
    try:
        record = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise DropError(
            Exit.NO_MEDIA, "The source returned invalid structured metadata."
        ) from error
    return record if isinstance(record, dict) else {}


def _objects(value: object):
    return (
        [element for element in value[:200] if isinstance(element, dict)]
        if isinstance(value, list)
        else []
    )


async def peertube(http: Http, url: str) -> Resolution | None:
    parsed = urlsplit(url)
    match = re.fullmatch(r"/(?:w|videos/watch)/([A-Za-z0-9-]{22}|[A-Fa-f0-9-]{36})/?", parsed.path)
    if not match:
        return None
    record = await _json(http, f"{parsed.scheme}://{parsed.netloc}/api/v1/videos/{match[1]}")
    if not any(record.get(key) == match[1] for key in ("uuid", "shortUUID")):
        return None
    privacy = record.get("privacy")
    if (
        not isinstance(privacy, dict)
        or privacy.get("id") not in {1, 2}
        or record.get("downloadEnabled") is not True
    ):
        raise DropError(Exit.RESTRICTED, "PeerTube has not enabled downloads for this video.")
    if record.get("isLive"):
        raise DropError(Exit.NO_MEDIA, "Live broadcasts are unavailable for finite delivery.")
    items = []
    files = _objects(record.get("files"))
    for playlist in _objects(record.get("streamingPlaylists")):
        files.extend(_objects(playlist.get("files")))
    for file in files[:200]:
        resolution = file.get("resolution")
        option = candidate(
            url,
            file.get("fileDownloadUrl"),
            Kind.VIDEO,
            name=text(record.get("name")),
            duration=number(record.get("duration")),
            width=integer(file.get("width")),
            height=integer(file.get("height"))
            or (integer(resolution.get("id")) if isinstance(resolution, dict) else None),
            fps=number(file.get("fps")),
            size=integer(file.get("size")),
            authorized_by="PeerTube download settings",
        )
        if option:
            items.append(option)
    return Resolution("PeerTube", url, url, [Item(match[1], items, Kind.VIDEO)] if items else [])


async def commons(http: Http, url: str) -> Resolution | None:
    parts = urlsplit(url)
    if host_of(url) != "commons.wikimedia.org" or not parts.path.startswith("/wiki/File:"):
        return None
    title = unquote(parts.path.removeprefix("/wiki/"))
    endpoint = (
        "https://commons.wikimedia.org/w/api.php?action=query&format=json&formatversion=2&redirects=1&prop=imageinfo&iiprop=url%7Csize%7Cmime%7Cextmetadata&iilimit=1&titles="
        + quote(title, safe="")
    )
    record = await _json(http, endpoint)
    query = record.get("query")
    if not isinstance(query, dict):
        return None
    for page in _objects(query.get("pages")):
        for file in _objects(page.get("imageinfo")):
            meta = file.get("extmetadata")
            if not isinstance(meta, dict):
                continue
            license_item = meta.get("LicenseUrl")
            label = meta.get("LicenseShortName")
            license = open_license(
                license_item.get("value") if isinstance(license_item, dict) else ""
            )
            license = license or open_license(label.get("value") if isinstance(label, dict) else "")
            if not license:
                continue
            artist = meta.get("Artist")
            credit = (
                text(BeautifulSoup(text(artist.get("value"), 4000), "html.parser").get_text(" "))
                if isinstance(artist, dict)
                else ""
            )
            option = candidate(
                url,
                file.get("url"),
                mime=text(file.get("mime")),
                width=integer(file.get("width")),
                height=integer(file.get("height")),
                size=integer(file.get("size")),
                name=title[5:],
                license=license,
                credit=credit,
                authorized_by="Wikimedia file license",
            )
            if option:
                return Resolution(
                    "Wikimedia Commons", url, url, [Item(title, [option], option.kind)]
                )
    return None


async def openverse(http: Http, url: str) -> Resolution | None:
    if host_of(url) != "openverse.org":
        return None
    match = re.fullmatch(r"/image/([a-fA-F0-9-]{36})/?", urlsplit(url).path)
    if not match:
        return None
    record = await _json(http, f"https://api.openverse.org/v1/images/{match[1]}/")
    license = open_license(record.get("license_url"))
    if not license:
        return None
    option = candidate(
        url,
        record.get("url"),
        Kind.IMAGE,
        width=integer(record.get("width")),
        height=integer(record.get("height")),
        size=integer(record.get("filesize")),
        name=text(record.get("title")),
        credit=text(record.get("creator")),
        license=license,
        authorized_by="Openverse license metadata",
    )
    return (
        Resolution("Openverse", url, url, [Item(match[1], [option], Kind.IMAGE)])
        if option
        else None
    )


async def archive(http: Http, url: str) -> Resolution | None:
    if host_of(url) not in {"archive.org", "www.archive.org"}:
        return None
    match = re.fullmatch(r"/details/([A-Za-z0-9_.-]{1,160})/?", urlsplit(url).path)
    if not match or match[1] in {".", ".."}:
        return None
    record = await _json(http, f"https://archive.org/metadata/{match[1]}")
    meta = record.get("metadata")
    if not isinstance(meta, dict):
        return None
    if any(
        str(meta.get(key, "")).lower() in {"true", "1", "yes"}
        for key in ("access-restricted-item", "no-download", "nodownload")
    ):
        raise DropError(Exit.RESTRICTED, "The Internet Archive item restricts downloading.")
    license_value = meta.get("licenseurl")
    license = open_license(
        license_value[0]
        if isinstance(license_value, list) and len(license_value) == 1
        else license_value
    )
    if not license:
        return None
    items = []
    for entry in _objects(record.get("files")):
        filename = text(entry.get("name"), 300)
        if (
            not filename
            or entry.get("source") != "original"
            or str(entry.get("private", "")).lower() in {"true", "1", "yes"}
        ):
            continue
        if filename.rsplit("/", 1)[-1].startswith(("__ia_thumb", "_")) or any(
            part in {".", ".."} for part in filename.split("/")
        ):
            continue
        option = candidate(
            url,
            f"https://archive.org/download/{match[1]}/{quote(filename, safe='/')}",
            name=filename.rsplit("/", 1)[-1],
            size=integer(entry.get("size")),
            license=license,
            credit=text(meta.get("creator")),
            authorized_by="Internet Archive item license",
        )
        if option and option.kind is not Kind.UNKNOWN:
            items.append(Item(filename, [option], option.kind))
    return Resolution("Internet Archive", url, url, items, len(items) > 1)


NATIVE: tuple[Callable[[Http, str], Awaitable[Resolution | None]], ...] = (
    commons,
    openverse,
    archive,
    peertube,
)
