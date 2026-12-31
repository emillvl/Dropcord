import asyncio
import math
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import httpx
from defusedxml import ElementTree as XML
from defusedxml.common import DefusedXmlException

from .errors import DropError, Exit
from .media import tool
from .model import Candidate, Kind, Protocol, integer, number
from .network import Http, content_range, length, raw_stream
from .storage import enough_space
from .urls import resource_url

MAX_SEGMENTS = 2000
_ATTR = re.compile(r'([A-Z0-9-]+)=("[^"\r\n]*"|[^,\r\n]*)')
_HLS_RANGE = re.compile(r"(\d{1,16})(?:@(\d{1,16}))?\Z")
_DASH_RANGE = re.compile(r"(\d{1,16})-(\d{1,16})\Z")
_TEMPLATE = re.compile(r"\$(RepresentationID|Bandwidth|Number|Time)(?:%0([1-9]|1[0-6])d)?\$")
_DURATION = re.compile(r"PT(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?\Z")


@dataclass(frozen=True, slots=True)
class Segment:
    url: str
    extent: tuple[int, int] | None = None


@dataclass(slots=True)
class Stream:
    variants: list[Candidate]
    segments: list[Segment]


def manifest_type(prefix: bytes) -> Protocol | None:
    content = prefix.removeprefix(b"\xef\xbb\xbf").lstrip()
    if content.startswith(b"#EXTM3U"):
        return Protocol.HLS
    if re.search(rb"<(?:[a-zA-Z0-9_]+:)?MPD\b", content[:1024]) and content.startswith(b"<"):
        return Protocol.DASH
    return None


def _unavailable(message="Dropcord can't assemble this stream layout."):
    return DropError(Exit.PROCESSING, message)


def _absolute(base: str, reference: object) -> str:
    if result := resource_url(base, reference):
        return result
    raise _unavailable("The stream listing contains an invalid media link.")


def _attrs(value: str) -> dict[str, str]:
    return {key: item.strip('"') for key, item in _ATTR.findall(value)}


def _hls_range(value: str, previous: Segment | None, url: str) -> tuple[int, int]:
    match = _HLS_RANGE.fullmatch(value)
    if not match or int(match[1]) < 1:
        raise _unavailable()
    if match[2] is not None:
        start = int(match[2])
    elif previous and previous.url == url and previous.extent:
        start = previous.extent[1] + 1
    else:
        raise _unavailable()
    return start, start + int(match[1]) - 1


def hls(url: str, payload: bytes, candidate: Candidate) -> Stream:
    try:
        lines = [line.strip() for line in payload.decode("utf-8-sig").splitlines() if line.strip()]
    except UnicodeError as error:
        raise _unavailable() from error
    if not lines or lines[0] != "#EXTM3U" or len(lines) > 12500:
        raise _unavailable()
    for line in lines:
        key = line.partition(":")[0]
        if (
            key in {"#EXT-X-KEY", "#EXT-X-SESSION-KEY"}
            and _attrs(line.partition(":")[2]).get("METHOD") != "NONE"
        ):
            raise DropError(Exit.RESTRICTED, "This HLS stream is encrypted or protected.")
        if key in {"#EXT-X-DISCONTINUITY", "#EXT-X-GAP", "#EXT-X-DEFINE"}:
            raise _unavailable()
    audio_groups = {}
    for line in lines:
        if line.startswith("#EXT-X-MEDIA:"):
            attributes = _attrs(line.partition(":")[2])
            if (
                attributes.get("TYPE") == "AUDIO"
                and attributes.get("GROUP-ID")
                and attributes.get("URI")
            ):
                key = attributes["GROUP-ID"]
                if key not in audio_groups or attributes.get("DEFAULT") == "YES":
                    audio_groups[key] = _absolute(url, attributes["URI"])
    variants = []
    for line, following in zip(lines, lines[1:]):
        if line.startswith("#EXT-X-STREAM-INF:") and not following.startswith("#"):
            attributes = _attrs(line.partition(":")[2])
            width, _, height = attributes.get("RESOLUTION", "").partition("x")
            codecs = attributes.get("CODECS", "").split(",")
            audio_codec = next(
                (codec for codec in codecs if codec.startswith(("mp4a", "opus", "ac-3", "ec-3"))),
                "",
            )
            video = next((codec for codec in codecs if codec and codec != audio_codec), "")
            variants.append(
                replace(
                    candidate,
                    url=_absolute(url, following),
                    kind=Kind.AUDIO if audio_codec and not video else candidate.kind,
                    width=integer(width),
                    height=integer(height),
                    fps=number(attributes.get("FRAME-RATE")),
                    bitrate=number(attributes.get("BANDWIDTH")),
                    video_codec=video,
                    audio_codec=audio_codec,
                    audio_url=audio_groups.get(attributes.get("AUDIO", "")),
                    audio_protocol=Protocol.HLS,
                )
            )
    if variants:
        if len(variants) > 128:
            raise _unavailable()
        return Stream(variants, [])
    if "#EXT-X-ENDLIST" not in lines:
        raise _unavailable("The HLS playlist is live or has no end marker.")
    segments: list[Segment] = []
    duration = 0.0
    time_tag = False
    extent = ""
    previous = None
    for line in lines[1:]:
        if line.startswith("#EXTINF:"):
            time_tag = True
            duration += number(line.partition(":")[2].partition(",")[0]) or 0
        elif line.startswith("#EXT-X-MAP:"):
            declarations = _attrs(line.partition(":")[2])
            address = _absolute(url, declarations.get("URI"))
            byte_range = declarations.get("BYTERANGE")
            segments.append(
                Segment(address, _hls_range(byte_range, None, address) if byte_range else None)
            )
        elif line.startswith("#EXT-X-BYTERANGE:"):
            extent = line.partition(":")[2]
        elif not line.startswith("#"):
            if not time_tag:
                raise _unavailable()
            address = _absolute(url, line)
            previous = Segment(address, _hls_range(extent, previous, address) if extent else None)
            segments.append(previous)
            time_tag = False
            extent = ""
    if not previous or time_tag or len(segments) > MAX_SEGMENTS:
        raise _unavailable()
    return Stream([replace(candidate, url=url, duration=duration or None)], segments)


def _dash_range(value: str | None) -> tuple[int, int] | None:
    if value is None:
        return None
    match = _DASH_RANGE.fullmatch(value)
    if not match or int(match[1]) > int(match[2]):
        raise _unavailable()
    return int(match[1]), int(match[2])


def _seconds(value: str) -> float:
    match = _DURATION.fullmatch(value)
    return (
        sum((number(part) or 0) * unit for part, unit in zip(match.groups(), (3600, 60, 1)))
        if match
        else 0
    )


def _base(parent: str, node) -> str:
    element = node.find("BaseURL")
    return _absolute(parent, (element.text or "").strip()) if element is not None else parent


@dataclass(slots=True)
class DashTrack:
    candidate: Candidate
    base: str
    template: dict[str, str]
    segment_list: Any
    timeline: Any
    id: str
    duration: float

    def segments(self) -> list[Segment]:
        if self.segment_list is not None:
            entries = self.segment_list.findall("SegmentURL")
            if not entries or len(entries) > MAX_SEGMENTS:
                raise _unavailable()
            output = []
            init = self.segment_list.find("Initialization")
            if init is not None:
                output.append(
                    Segment(
                        _absolute(self.base, init.get("sourceURL", self.base)),
                        _dash_range(init.get("range")),
                    )
                )
            for item in entries:
                output.append(
                    Segment(
                        _absolute(self.base, item.get("media", self.base)),
                        _dash_range(item.get("mediaRange")),
                    )
                )
            return output
        if not self.template:
            if self.base != self.candidate.url and not self.base.endswith("/"):
                return [Segment(self.base)]
            raise _unavailable()
        step = integer(self.template.get("duration"))
        scale = integer(self.template.get("timescale")) or 1
        first = integer(self.template.get("startNumber")) or 1
        points: list[int] = []
        time: int | None = 0
        if self.timeline is not None:
            timeline = list(self.timeline.findall("S"))
            for position, entry in enumerate(timeline):
                time = integer(entry.get("t")) if entry.get("t") is not None else time
                duration = integer(entry.get("d"))
                repeat = entry.get("r", "0")
                if time is None or not duration or not re.fullmatch(r"-?\d{1,7}", repeat):
                    raise _unavailable()
                count = int(repeat) + 1
                if count == 0:
                    after = (
                        integer(timeline[position + 1].get("t"))
                        if position + 1 < len(timeline)
                        else self.duration * scale
                    )
                    if after is None or after <= time:
                        raise _unavailable()
                    count = math.ceil((after - time) / duration)
                if not 0 < count <= MAX_SEGMENTS - len(points):
                    raise _unavailable()
                points.extend(time + offset * duration for offset in range(count))
                time += count * duration
        elif step and self.duration:
            count = math.ceil(self.duration * scale / step)
            if not 0 < count <= MAX_SEGMENTS:
                raise _unavailable()
            points = [index * step for index in range(count)]
        if not points or "media" not in self.template:
            raise _unavailable()

        def expand(pattern: str, index: int, point: int) -> Segment:
            values = {
                "RepresentationID": self.id,
                "Bandwidth": str(int(self.candidate.bitrate or 0)),
                "Number": str(index),
                "Time": str(point),
            }

            def substitute(match: re.Match) -> str:
                value = values[match[1]]
                return value.zfill(int(match[2])) if match[2] else value

            result = _TEMPLATE.sub(substitute, pattern.replace("$$", "\x00"))
            if "$" in result:
                raise _unavailable()
            return Segment(_absolute(self.base, result.replace("\x00", "$")))

        segments = [
            expand(self.template["media"], first + index, point)
            for index, point in enumerate(points)
        ]
        if self.template.get("initialization"):
            segments.insert(0, expand(self.template["initialization"], first, points[0]))
        return segments


def dash(url: str, payload: bytes, option: Candidate) -> list[DashTrack]:
    try:
        root = XML.fromstring(payload, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (XML.ParseError, DefusedXmlException, ValueError) as error:
        raise _unavailable("Dropcord couldn't read the DASH stream listing.") from error
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
        if node.tag == "ContentProtection":
            raise DropError(Exit.RESTRICTED, "This DASH stream is protected.")
    periods = root.findall("Period")
    if root.tag != "MPD" or root.get("type", "static") != "static" or len(periods) != 1:
        raise _unavailable("Dropcord supports completed DASH streams with one period.")
    period = periods[0]
    period_base = _base(_base(url, root), period)
    duration = _seconds(period.get("duration", root.get("mediaPresentationDuration", "")))
    tracks: list[DashTrack] = []
    for group in period.findall("AdaptationSet"):
        group_base = _base(period_base, group)
        for entry in group.findall("Representation"):
            if len(tracks) >= 128:
                raise _unavailable()
            mime = entry.get("mimeType", group.get("mimeType", ""))
            media = entry.get("contentType", group.get("contentType", mime.partition("/")[0]))
            if media not in {"video", "audio"}:
                continue
            quality = {**group.attrib, **entry.attrib}
            kind = Kind.VIDEO if media == "video" else Kind.AUDIO
            rate, _, divisor = quality.get("frameRate", "").partition("/")
            fps = number(rate)
            if fps:
                fps /= number(divisor) or 1
            identifier = quality.get("id", str(len(tracks) + 1))
            template: dict[str, str] = {}
            timeline = None
            segment_list = None
            for parent in (period, group, entry):
                segment_template = parent.find("SegmentTemplate")
                if segment_template is not None:
                    template.update(segment_template.attrib)
                    if segment_template.find("SegmentTimeline") is not None:
                        timeline = segment_template.find("SegmentTimeline")
                if parent.find("SegmentList") is not None:
                    segment_list = parent.find("SegmentList")
            choice = replace(
                option,
                kind=kind,
                protocol=Protocol.DASH,
                url=url,
                stream_id=f"{len(tracks) + 1}",
                width=integer(quality.get("width")),
                height=integer(quality.get("height")),
                fps=fps,
                bitrate=number(quality.get("bandwidth")),
                duration=duration or None,
                video_codec=quality.get("codecs", "") if kind is Kind.VIDEO else "",
                audio_codec=quality.get("codecs", "") if kind is Kind.AUDIO else "",
            )
            tracks.append(
                DashTrack(
                    choice,
                    _base(group_base, entry),
                    template,
                    segment_list,
                    timeline,
                    identifier,
                    duration,
                )
            )
    if not tracks:
        raise _unavailable()
    return tracks


def manifest_options(url: str, payload: bytes, option: Candidate) -> list[Candidate]:
    if option.protocol is Protocol.DASH:
        tracks = dash(url, payload, option)
        return [track.candidate for track in tracks]
    return hls(url, payload, option).variants


async def _segments(http: Http, segments: list[Segment], path: Path) -> Path:
    with path.open("wb") as destination:
        for segment in segments:
            headers = {}
            if segment.extent:
                start, end = segment.extent
                headers["Range"] = f"bytes={start}-{end}"
            async with http.open(segment.url, headers=headers) as response:
                expected = length(response)
                if segment.extent:
                    confirmed = content_range(response)
                    if (
                        response.status_code != 206
                        or not confirmed
                        or confirmed[:2] != segment.extent
                    ):
                        raise _unavailable(
                            "The server didn't confirm the requested part of the stream."
                        )
                    expected = confirmed[1] - confirmed[0] + 1
                elif response.status_code != 200:
                    raise _unavailable("The server sent an incomplete stream segment.")
                enough_space(path.parent, expected or 0)
                size = 0
                try:
                    async for data in raw_stream(response):
                        if size % (8 * 1024 * 1024) == 0:
                            enough_space(path.parent, len(data))
                        destination.write(data)
                        size += len(data)
                except httpx.TransportError as error:
                    raise DropError(
                        Exit.NETWORK, "The connection dropped while downloading a stream segment."
                    ) from error
                if not size or expected is not None and size != expected:
                    raise _unavailable("A stream segment ended before it was complete.")
        destination.flush()
        os.fsync(destination.fileno())
    return path


async def mux(video: Path, audio: Path | None, output: Path) -> Path:
    args = ["-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file", "-i", str(video)]
    if audio:
        args.extend(
            ["-protocol_whitelist", "file", "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0"]
        )
    else:
        args.extend(["-map", "0:V:0?", "-map", "0:a:0?"])
    await tool("ffmpeg", *args, "-c", "copy", "-f", "matroska", str(output), timeout=180)
    return output


async def assemble(http: Http, option: Candidate, base: Path) -> Path:
    landed, payload = await http.metadata(option.url)
    other = None
    if option.protocol is Protocol.DASH:
        tracks = dash(landed, payload, option)
        video = [track for track in tracks if track.candidate.kind is Kind.VIDEO]
        audio = [track for track in tracks if track.candidate.kind is Kind.AUDIO]
        selected = next(
            (track for track in video or audio if track.candidate.stream_id == option.stream_id),
            max(video or audio, key=lambda track: track.candidate.rank()),
        )
        main = selected.segments()
        if video and audio:
            other = max(audio, key=lambda track: track.candidate.rank()).segments()
    else:
        main, audio_url = await _hls_track(http, option, landed, payload)
        if audio_url:
            url, protocol = audio_url
            other = (
                await _hls_audio_segments(http, url) if protocol is Protocol.HLS else [Segment(url)]
            )
    async with asyncio.TaskGroup() as group:
        first = group.create_task(_segments(http, main, base.with_suffix(".track")))
        second = (
            group.create_task(_segments(http, other, base.with_suffix(".audio"))) if other else None
        )
    return await mux(first.result(), second.result() if second else None, base.with_suffix(".mkv"))


async def _hls_audio_segments(http: Http, url: str) -> list[Segment]:
    landed, payload = await http.metadata(url)
    option = Candidate(landed, Kind.AUDIO, Protocol.HLS)
    segments, _ = await _hls_track(http, option, landed, payload)
    return segments


async def fetch_hls_audio(http: Http, url: str, path: Path) -> Path:
    return await _segments(http, await _hls_audio_segments(http, url), path)


async def _hls_track(
    http: Http, option: Candidate, url: str, payload: bytes
) -> tuple[list[Segment], tuple[str, Protocol] | None]:
    seen = set()
    audio = (option.audio_url, option.audio_protocol) if option.audio_url else None
    for _ in range(4):
        if url in seen:
            break
        seen.add(url)
        plan = hls(url, payload, option)
        if plan.segments:
            return plan.segments, audio
        choice = max(plan.variants, key=Candidate.rank)
        if choice.audio_url:
            audio = (choice.audio_url, Protocol.HLS)
        url, payload = await http.metadata(choice.url)
    raise _unavailable("Dropcord reached its limit on nested HLS playlists.")
