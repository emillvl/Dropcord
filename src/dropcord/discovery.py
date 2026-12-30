import json
import re
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Tag

from .media import hint
from .model import Candidate, Item, Kind, Protocol, integer, text
from .urls import resource_url

_COLLECTION = re.compile(
    r"(?:^|/)(albums?|galler(?:y|ies)|carousel|collections?|playlists?)(?:/|$)", re.I
)
_INCIDENTAL = re.compile(
    r"(?:^|[-_\s/])(?:logo|avatar|sprite|icon|badge|poster|recommendations?|related|advert(?:isement|ising)?|tracking)(?:[-_\s/.]|$)",
    re.I,
)
_DISABLED = {"false", "0", "none", "disabled", "denied", "no"}
_TYPES = {"ImageObject": Kind.IMAGE, "VideoObject": Kind.VIDEO, "AudioObject": Kind.AUDIO}
_META_LICENSE = {"license", "dc.rights", "dcterms.license", "cc:license"}
_META_DENIED = {"download-enabled", "download-allowed", "video:downloadable", "og:downloadable"}


@dataclass(slots=True)
class Page:
    items: list[Item] = field(default_factory=list)
    embeds: list[str] = field(default_factory=list)
    title: str = ""
    license: str = ""
    credit: str = ""
    video: bool = False
    collection: bool = False
    restricted: bool = False
    permitted: bool = False
    dynamic: bool = False
    ambiguous: bool = False
    offers: set[str] = field(default_factory=set, repr=False)


def open_license(value: object) -> str:
    if isinstance(value, dict):
        return open_license(value.get("@id") or value.get("url"))
    if not isinstance(value, str) or len(value) > 500:
        return ""
    label = value.strip().casefold()
    if label in {"public domain", "cc0", "cc0 1.0", "cc by 4.0", "cc by-sa 4.0"}:
        return value.strip()
    try:
        parsed = urlsplit(label)
    except ValueError:
        return ""
    if parsed.scheme in {"http", "https"} and parsed.netloc in {
        "creativecommons.org",
        "www.creativecommons.org",
    }:
        if re.fullmatch(
            r"/(?:licenses/(?:by|by-sa|by-nd|by-nc|by-nc-sa|by-nc-nd)|publicdomain/(?:zero|mark))/[1-4]\.0(?:/.*)?",
            parsed.path,
        ):
            return value.strip()
    return ""


def candidate(
    base: str,
    value: object,
    kind: Kind = Kind.UNKNOWN,
    *,
    mime: str = "",
    **metadata,
) -> Candidate | None:
    url = resource_url(base, value)
    if not url:
        return None
    protocol, suggested = hint(urlsplit(url).path, mime)
    if kind is Kind.UNKNOWN and suggested:
        kind = suggested.kind
    if kind is Kind.UNKNOWN and protocol is not Protocol.FILE:
        kind = Kind.VIDEO
    return Candidate(
        url, kind, protocol, suggested.extension if suggested else "", mime, **metadata
    )


def _attr(node: Tag, name: str) -> str:
    value = node.get(name, "")
    return " ".join(value) if isinstance(value, list) else str(value)


def _inside(node: Tag, names: set[str]) -> bool:
    return any(parent.name in names for parent in node.parents)


def _relevant(node: Tag) -> bool:
    return not _inside(
        node, {"nav", "aside", "header", "footer", "template", "noscript"}
    ) and not any(
        _INCIDENTAL.search(_attr(tag, "id") + " " + _attr(tag, "class"))
        for tag in [node, *list(node.parents)[:10]]
    )


def _structured(soup: BeautifulSoup) -> list[dict]:
    visited = 0
    entries = []
    queue = []
    for script in soup.find_all("script", type="application/ld+json", limit=32):
        data = script.string
        if data and len(data) < 256 * 1024:
            try:
                queue.append(json.loads(data))
            except (ValueError, RecursionError):
                continue
    while queue and visited < 160:
        entry = queue.pop(0)
        visited += 1
        if isinstance(entry, list):
            queue[0:0] = entry[:160]
        elif isinstance(entry, dict):
            entries.append(entry)
            for key in (
                "@graph",
                "mainEntity",
                "video",
                "audio",
                "associatedMedia",
                "itemListElement",
                "item",
            ):
                if key in entry:
                    queue.append(entry[key])
    return entries


def _recognized_type(entry: dict) -> str:
    raw = entry.get("@type", "")
    names = raw if isinstance(raw, list) else [raw]
    types = [name.rsplit("/", 1)[-1] for name in names if isinstance(name, str)]
    return next((name for name in types if name in _TYPES), types[0] if types else "")


def _literal_true(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.casefold() in {"true", "1", "yes"})


def _srcset(value: str):
    # Commas in URLs are legal. Parse the URL token through whitespace first.
    rest = value[:12000]
    for _ in range(24):
        rest = rest.lstrip(" ,\t\r\n")
        match = re.match(r"([^\s]+)(.*)\Z", rest, flags=re.S)
        if not match:
            return
        url, rest = match.groups()
        if url.endswith(","):
            yield url.rstrip(","), None
            continue
        descriptor, _, rest = rest.partition(",")
        descriptor = descriptor.strip()
        yield url, integer(descriptor[:-1]) if descriptor.endswith("w") else None


def inspect_html(url: str, html: str | bytes, *, video_only: bool = False) -> Page:
    soup = BeautifulSoup(html, "html.parser")
    page = Page(video=video_only, collection=bool(_COLLECTION.search(urlsplit(url).path)))
    meta: dict[str, list[str]] = {}
    for node in soup.find_all("meta", limit=160):
        key = (_attr(node, "property") or _attr(node, "name")).casefold()
        content = _attr(node, "content").strip()
        if key and content:
            meta.setdefault(key, []).append(content)
    for node in soup.select("link[rel~=license], a[rel~=license]")[:16]:
        page.license = open_license(_attr(node, "href"))
        if page.license:
            break
    page.license = page.license or next(
        (
            label
            for key in sorted(_META_LICENSE)
            for value in meta.get(key, [])
            if (label := open_license(value))
        ),
        "",
    )
    page.credit = text(next(iter(meta.get("author", [])), ""))
    page.title = text(
        next(iter(meta.get("og:title", [])), soup.title.get_text() if soup.title else "")
    )
    page.collection |= bool(
        soup.select_one(
            "[data-gallery], [data-carousel], [data-playlist], [itemtype$='CollectionPage']"
        )
    )
    page.restricted = any(
        value.casefold() in _DISABLED for key in _META_DENIED for value in meta.get(key, [])
    )
    page.restricted |= any(
        "nodownload" in _attr(node, "controlslist").casefold().split()
        or _attr(node, "data-download-enabled").casefold() in _DISABLED
        for node in soup.select("video, audio, [data-download-enabled]")[:100]
        if _relevant(node)
    )
    page.permitted = bool(page.license)
    page.dynamic = any(
        _attr(node, "type") in {"", "module", "application/javascript", "text/javascript"}
        for node in soup.find_all("script", limit=64)
    )
    entries = _structured(soup)
    for entry in entries:
        entry_type = _recognized_type(entry)
        page.collection |= entry_type in {"CollectionPage", "MediaGallery"}
        if entry_type in _TYPES:
            page.video |= entry_type == "VideoObject"
            for key in ("isDownloadable", "downloadEnabled", "allowDownload"):
                if key in entry and str(entry[key]).casefold() in _DISABLED:
                    page.restricted = True
    page.video |= bool(
        meta.get("og:video") or meta.get("og:video:url") or meta.get("og:video:secure_url")
    )
    page.video |= (
        any(_relevant(node) for node in soup.find_all("video", limit=40)) and not page.collection
    )
    if page.restricted:
        return page

    groups: dict[str, list[Candidate]] = {}
    element_keys: dict[int, str] = {}

    def add(key: str, option: Candidate | None):
        if option and (not page.video or page.collection or option.kind is Kind.VIDEO):
            groups.setdefault(key, []).append(option)

    def element_key(node: Tag, *, anchored=True) -> str:
        identity = node
        if anchored and page.collection:
            parent = node.find_parent(["figure", "li"])
            identity = parent or node
        return element_keys.setdefault(id(identity), f"html-{len(element_keys) + 1}")

    base_tag = soup.find("base", href=True)
    base = resource_url(url, _attr(base_tag, "href")) if isinstance(base_tag, Tag) else None
    base = base or url
    for node in soup.find_all(["a", "video", "audio", "img", "iframe"], limit=280):
        if not _relevant(node):
            continue
        in_main = _inside(node, {"main", "article", "figure"})
        key = element_key(node)
        if node.name == "a":
            download = node.has_attr("download") or _attr(node, "rel").casefold() in {
                "enclosure",
                "download",
            }
            if not download:
                continue
            href = _attr(node, "href")
            option = candidate(
                base,
                href,
                mime=_attr(node, "type"),
                name=text(_attr(node, "download")),
                relevance=100,
                authorized_by="Explicit download link",
            )
            if option and not _INCIDENTAL.search(urlsplit(option.url).path):
                page.permitted = True
                page.offers.add(option.url)
                # An opaque link remains eligible for byte validation. A known poster
                # can never stand in for a Reel or other single video.
                if page.video and not page.collection and option.kind is Kind.UNKNOWN:
                    option = replace(option, kind=Kind.VIDEO)
                add(key, option)
        elif node.name == "iframe" and (in_main or page.video) and page.permitted:
            if embed := resource_url(base, _attr(node, "src")):
                if not _INCIDENTAL.search(urlsplit(embed).path):
                    page.embeds.append(embed)
        elif page.license and (in_main or node.name in {"video", "audio"}):
            kind = {"video": Kind.VIDEO, "audio": Kind.AUDIO, "img": Kind.IMAGE}.get(node.name)
            if not kind:
                continue
            width, height = integer(_attr(node, "width")), integer(_attr(node, "height"))
            if kind is Kind.IMAGE and (
                (width is not None and width < 64) or (height is not None and height < 64)
            ):
                continue
            common = dict(
                name=page.title,
                relevance=80 if in_main else 65,
                license=page.license,
                credit=page.credit,
                authorized_by="Published open license",
            )
            sources = [
                (attr, None, "") for attr in (_attr(node, "src"), _attr(node, "data-src")) if attr
            ]
            sources.extend((src, size, "") for src, size in _srcset(_attr(node, "srcset")))
            picture = node.find_parent("picture") if node.name == "img" else None
            for child in (picture or node).find_all("source", limit=24):
                sources.extend(
                    (src, size, _attr(child, "type"))
                    for src, size in _srcset(_attr(child, "srcset"))
                )
                if src := _attr(child, "src"):
                    sources.append((src, None, _attr(child, "type")))
            for src, size, mime in sources:
                if not _INCIDENTAL.search(src.partition("?")[0]):
                    scaled = round(height * size / width) if size and width and height else height
                    add(
                        key,
                        candidate(
                            base, src, kind, mime=mime, width=size or width, height=scaled, **common
                        ),
                    )

    for index, entry in enumerate(entries):
        kind = _TYPES.get(_recognized_type(entry))
        if not kind:
            continue
        license = open_license(entry.get("license")) or page.license
        is_offer = any(
            _literal_true(entry.get(key))
            for key in ("isDownloadable", "downloadEnabled", "allowDownload")
        )
        if not license and not is_offer:
            continue
        page.permitted = True
        if isinstance(entry.get("embedUrl"), str) and (
            embed := resource_url(base, entry["embedUrl"])
        ):
            page.embeds.append(embed)
        creator = entry.get("creator")
        credit = text(creator.get("name")) if isinstance(creator, dict) else text(creator)
        add(
            f"structured-{index}",
            candidate(
                base,
                entry.get("contentUrl"),
                kind,
                mime=text(entry.get("encodingFormat")),
                name=text(entry.get("name")) or page.title,
                width=integer(entry.get("width")),
                height=integer(entry.get("height")),
                size=integer(entry.get("contentSize")),
                relevance=90,
                license=license,
                credit=credit or page.credit,
                authorized_by="Structured download metadata"
                if is_offer
                else "Published open license",
            ),
        )

    if page.license and (not page.collection or not groups):
        for prefix, kind in (("video", Kind.VIDEO), ("audio", Kind.AUDIO), ("image", Kind.IMAGE)):
            values = (
                meta.get(f"og:{prefix}:secure_url", [])
                + meta.get(f"og:{prefix}:url", [])
                + meta.get(f"og:{prefix}", [])
            )
            for value in values[:16]:
                add(
                    f"og-{prefix}",
                    candidate(
                        base,
                        value,
                        kind,
                        name=page.title,
                        relevance=60,
                        license=page.license,
                        credit=page.credit,
                        mime=next(iter(meta.get(f"og:{prefix}:type", [])), ""),
                        width=integer(next(iter(meta.get(f"og:{prefix}:width", [])), None)),
                        height=integer(next(iter(meta.get(f"og:{prefix}:height", [])), None)),
                        authorized_by="Published open license",
                    ),
                )

    page.items, page.ambiguous = select(groups, page.collection)
    return page


def select(groups: dict[str, list[Candidate]], collection: bool) -> tuple[list[Item], bool]:
    items: list[Item] = []
    for key, options in groups.items():
        urls = {option.url for option in options}
        existing = next(
            (item for item in items if any(option.url in urls for option in item.candidates)), None
        )
        if existing:
            existing.candidates.extend(options)
        elif len(items) < 200:
            items.append(Item(key, options, options[0].kind))
        else:
            return [], True
    if len(items) <= 1 or collection:
        return items, False
    relevance = [max(entry.relevance for entry in item.candidates) for item in items]
    best = max(relevance)
    first = items[relevance.index(best)]
    if relevance.count(best) == 1:
        return [first], False
    return [], True
