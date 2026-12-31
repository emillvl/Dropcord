import asyncio
import os
import sqlite3
import sys
import time
from contextlib import aclosing, suppress
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import httpx

from .cache import Cache, Job
from .cli import Command, Mode
from .clipboard import Clipboard, dibv5
from .errors import DropError, Exit
from .media import Media, validate
from .model import Candidate, Item, Kind, Protocol, Resolution, text
from .network import Http
from .router import Discovery, Router
from .storage import os_error, output_directory, safe_name, save, supplied_name
from .streams import assemble, fetch_hls_audio, mux
from .terminal import Color, DownloadProgress, line, trace
from .transfer import Seed, Transfer
from .windows import known_folder, media_folder

_VIDEO_COPY_ERROR = "Can't copy videos to the clipboard."


@dataclass(slots=True)
class Prepared:
    file: Path
    media: Media
    candidate: Candidate

    @property
    def name(self) -> str:
        return safe_name(
            self.candidate.name or supplied_name(self.candidate.url), self.media.extension
        )


def _number_setting(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except ValueError:
        value = default
    return value if minimum <= value <= maximum else default


def run(command: Command) -> int:
    return run_at(command, known_folder("LocalAppData") / "Dropcord")


def run_at(command: Command, root: Path, *, fixture=None) -> int:
    try:
        if command.mode is Mode.CLEAN:
            result = Cache(root).sweep(Clipboard(), full=True)
            files = "file" if result.files == 1 else "files"
            size = "byte" if result.bytes == 1 else "bytes"
            line(f"Removed {result.files} cached {files} ({result.bytes:,} {size}).", Color.SUCCESS)
            if result.deferred:
                line(
                    "Warning: Some cache files could not be checked or removed.",
                    Color.WARNING,
                    file=sys.stderr,
                )
            return 0
        if command.directory is not None:
            output_directory(command.directory, root)
        return asyncio.run(_run(command, root, fixture=fixture))
    except TimeoutError as error:
        raise DropError(
            Exit.NETWORK, "Dropcord reached its time limit for this request."
        ) from error
    except sqlite3.Error as error:
        raise DropError(Exit.STORAGE, "Dropcord couldn't access its cache database.") from error


async def _run(command: Command, root: Path, *, fixture=None) -> int:
    line("Finding media...")
    timeout = _number_setting("DROPCORD_HTTP_TIMEOUT", 15, 1, 120)
    job_timeout = _number_setting("DROPCORD_JOB_TIMEOUT", 1800, 5, 12 * 3600)
    async with (
        asyncio.timeout(job_timeout),
        Http(timeout=timeout, fixture=fixture) as http,
    ):
        if command.mode is Mode.INFO:
            router = Router(http, True)
            async with aclosing(router.resolve(command.url)) as choices:
                async for choice in choices:
                    describe(choice.result)
                    return 0
            raise router.error()

        target = _number_setting("DROPCORD_CACHE_TARGET_MIB", 2048, 1, 1024 * 1024)
        cache = Cache(root, target=int(target * 1024**2))
        clipboard = Clipboard() if os.name == "nt" else None
        if clipboard is not None:
            with suppress(DropError, OSError, sqlite3.Error):
                cache.sweep(clipboard)
        with cache.job() as job:
            for refresh in range(2):
                router = Router(http, False)
                last = None
                attempted = False
                async with aclosing(router.resolve(command.url)) as choices:
                    async for choice in choices:
                        attempted = True
                        try:
                            return await _deliver(http, choice, command, job, clipboard)
                        except DropError as error:
                            if error.stops_discovery or error.code in {
                                Exit.DESTINATION,
                                Exit.CLIPBOARD,
                            }:
                                raise
                            last = error
                if not (
                    attempted
                    and last
                    and last.code in {Exit.NO_MEDIA, Exit.EXPIRED}
                    and refresh == 0
                ):
                    raise last or router.error()
                trace("Looking up a fresh media link.")
    raise DropError(Exit.INTERNAL, "Dropcord couldn't finish the media request.")


async def _deliver(
    http: Http, choice: Discovery, command: Command, job: Job, clipboard: Clipboard | None
) -> int:
    items = choice.result.items
    if command.mode is Mode.COPY and any(item.kind is Kind.VIDEO for item in items):
        raise DropError(Exit.CLIPBOARD, _VIDEO_COPY_ERROR)
    semaphore = asyncio.Semaphore(3)
    stop = asyncio.Event()
    progress = DownloadProgress(sys.stderr) if len(items) == 1 and sys.stderr.isatty() else None
    job.state("DOWNLOADING")

    async def prepare(item: Item, seed: Seed | None) -> Prepared | DropError:
        async with semaphore:
            if stop.is_set():
                return DropError(
                    Exit.NO_MEDIA, "Skipped after an access restriction or rate limit."
                )
            try:
                return await _prepare(http, item, job, seed, progress)
            except DropError as error:
                if error.stops_discovery:
                    stop.set()
                return error

    results = await asyncio.gather(
        *(prepare(item, choice.seed if index == 0 else None) for index, item in enumerate(items))
    )
    job.state("VALIDATING")
    valid = [result for result in results if isinstance(result, Prepared)]
    failures = [result for result in results if isinstance(result, DropError)]
    if not valid:
        if len(items) > 1:
            _report_failures(results)
        raise next((error for error in failures if error.stops_discovery), failures[0])
    job.state("READY")
    if command.mode is Mode.COPY:
        if any(item.media.kind is Kind.VIDEO for item in valid):
            raise DropError(Exit.CLIPBOARD, _VIDEO_COPY_ERROR)
        if failures:
            _report_failures(results)
            raise next(
                (error for error in failures if error.stops_discovery),
                DropError(Exit.PARTIAL, "Couldn't copy the collection because some files failed."),
            )
        if clipboard is None:
            raise DropError(Exit.CLIPBOARD, "Copying files to the clipboard requires Windows.")
        bitmap = (
            await asyncio.to_thread(dibv5, valid[0].file)
            if len(valid) == 1 and valid[0].media.kind is Kind.IMAGE
            else None
        )
        paths = job.pin([(item.file, item.name, item.media.kind) for item in valid])
        native = clipboard.publish(paths, bitmap)
        files = "file" if len(paths) == 1 else "files"
        line(f"Copied {len(paths)} {files} to the clipboard.", Color.SUCCESS)
        if bitmap and not native:
            line(
                "Warning: Windows couldn't copy the image format. You can paste the original file.",
                Color.WARNING,
                file=sys.stderr,
            )
        return 0

    saved = 0
    for index, result in enumerate(results, 1):
        if isinstance(result, DropError):
            continue
        try:
            directory = (
                command.directory
                if command.directory is not None
                else media_folder(result.media.kind)
            )
            actual = save(result.file, directory, result.name, job.cache.root)
        except DropError as error:
            results[index - 1] = error
        else:
            saved += 1
            line(f"Saved: {actual}", Color.SUCCESS)
            _credit(result.candidate)
    if saved < len(items):
        if saved:
            line(f"Warning: Saved {saved} of {len(items)} files.", Color.WARNING, file=sys.stderr)
        _report_failures(results)
        return (
            Exit.PARTIAL
            if saved
            else next(error.code for error in results if isinstance(error, DropError))
        )
    return 0


def _report_failures(results) -> None:
    for index, result in enumerate(results, 1):
        if isinstance(result, DropError):
            line(f"Error: Item {index}. {result}", Color.ERROR, file=sys.stderr)


async def _prepare(
    http: Http, item: Item, job: Job, seed: Seed | None, progress: DownloadProgress | None
) -> Prepared:
    error = DropError(Exit.NO_MEDIA, "No usable format was available for this item.")
    for number, option in enumerate(item.ranked(), 1):
        trace(f"Trying format {number} ({option.kind}, {option.protocol}).")
        try:
            if option.expires and time.time() >= option.expires:
                raise DropError(Exit.EXPIRED, "The selected media link has expired.")
            path = job.directory / uuid4().hex
            if option.protocol is Protocol.FILE:
                try:
                    file = await Transfer(
                        http, path.with_suffix(".part"), progress.update if progress else None
                    ).fetch(option.url, seed)
                finally:
                    if progress is not None:
                        progress.finish()
                seed = None
                if option.audio_url:
                    audio_path = path.with_suffix(".audio")
                    if option.audio_protocol is Protocol.HLS:
                        audio = await fetch_hls_audio(http, option.audio_url, audio_path)
                    else:
                        audio = await Transfer(http, audio_path).fetch(option.audio_url)
                    await validate(file, Kind.VIDEO)
                    await validate(audio, Kind.AUDIO)
                    line("Combining video and audio...")
                    file = await mux(file, audio, path.with_suffix(".mkv"))
            else:
                line("Assembling the stream...")
                try:
                    file = await assemble(http, option, path)
                except ExceptionGroup as group:
                    errors = [cause for cause in group.exceptions if isinstance(cause, DropError)]
                    if errors:
                        raise next(
                            (cause for cause in errors if cause.stops_discovery), errors[0]
                        ) from group
                    filesystem = next(
                        (cause for cause in group.exceptions if isinstance(cause, OSError)), None
                    )
                    if filesystem:
                        raise os_error(filesystem, Exit.STORAGE) from group
                    raise
            trace("Download complete. Checking the file.")
            expected = item.kind if item.kind is not Kind.UNKNOWN else Kind.UNKNOWN
            media = await validate(file, expected)
            if (
                (option.audio_codec or option.audio_url)
                and media.kind is Kind.VIDEO
                and not media.audio_codec
            ):
                raise DropError(
                    Exit.INVALID_MEDIA, "The video is missing the audio track listed by the source."
                )
            trace(f"Verified {media.kind} file ({media.extension}).")
            return Prepared(file, media, option)
        except DropError as failure:
            if failure.stops_discovery:
                raise
            error = failure
            trace(f"Format failed (exit {error.code}). {error}")
        except (OSError, httpx.TransportError) as failure:
            error = (
                os_error(failure, Exit.STORAGE)
                if isinstance(failure, OSError)
                else DropError(Exit.NETWORK, "The download was interrupted.")
            )
            if error.stops_discovery:
                raise error from failure
    raise error


def _credit(option: Candidate) -> None:
    labels = [label for label in (text(option.credit), text(option.license)) if label]
    if labels:
        line(" | ".join(labels))


def describe(result: Resolution) -> None:
    line(f"Found via {result.source}")
    for index, item in enumerate(result.items, 1):
        if result.collection and len(result.items) > 1:
            line(f"Item {index} of {len(result.items)}")
        for option in item.ranked():
            words = [
                option.kind.value.capitalize(),
                option.container.upper() or option.protocol.value.upper(),
            ]
            if option.width or option.height:
                words.append(f"{option.width or '?'}×{option.height or '?'}")
            if option.fps is not None:
                words.append(f"{option.fps:g} fps")
            if option.duration is not None:
                words.append(f"{option.duration:g} s")
            if option.size is not None:
                words.append(f"{option.size:,} bytes")
            words.extend(text(codec) for codec in (option.video_codec, option.audio_codec) if codec)
            title = text(option.name)
            line("  " + " | ".join(words + ([title] if title else [])))
            _credit(option)
