import math
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum


class Kind(StrEnum):
    IMAGE = "image"
    ANIMATION = "animation"
    VIDEO = "video"
    AUDIO = "audio"
    UNKNOWN = "unknown"


class Protocol(StrEnum):
    FILE = "file"
    HLS = "hls"
    DASH = "dash"


@dataclass(frozen=True, slots=True)
class Candidate:
    url: str = field(repr=False)
    kind: Kind = Kind.UNKNOWN
    protocol: Protocol = Protocol.FILE
    container: str = ""
    content_type: str = ""
    name: str = ""
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    duration: float | None = None
    size: int | None = None
    video_codec: str = ""
    audio_codec: str = ""
    bitrate: float | None = None
    relevance: int = 0
    credit: str = ""
    license: str = ""
    authorized_by: str = ""
    audio_url: str | None = field(default=None, repr=False)
    audio_protocol: Protocol = Protocol.FILE
    expires: float | None = None
    stream_id: str = ""

    def rank(self) -> tuple:
        return (
            self.relevance,
            (self.width or 0) * (self.height or 0) or self.height or self.width or 0,
            self.fps or 0,
            self.bitrate or 0,
            bool(self.audio_codec or self.audio_url),
            self.size or 0,
        )


@dataclass(slots=True)
class Item:
    id: str
    candidates: list[Candidate]
    kind: Kind = Kind.UNKNOWN

    def ranked(self) -> list[Candidate]:
        seen = set()
        candidates = []
        for entry in sorted(self.candidates, key=Candidate.rank, reverse=True):
            key = (entry.url, entry.audio_url, entry.stream_id)
            if key not in seen:
                seen.add(key)
                candidates.append(entry)
        return candidates


@dataclass(slots=True)
class Resolution:
    source: str
    original: str = field(repr=False)
    canonical: str = field(repr=False)
    items: list[Item] = field(default_factory=list)
    collection: bool = False
    linked_media: str | None = field(default=None, repr=False)


def text(value: object, limit: int = 160) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(c for c in value[:limit] if unicodedata.category(c) not in {"Cc", "Cf"}).strip()


def number(value: object) -> float | None:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    return result if math.isfinite(result) and 0 <= result <= 2**53 else None


def integer(value: object) -> int | None:
    result = number(value)
    return int(result) if result is not None and result.is_integer() else None
