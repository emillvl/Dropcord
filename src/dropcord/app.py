import asyncio
import os
import sqlite3
import sys
import time
import tomllib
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
from .network import Http, Session
from .router import Discovery, Router, trace
from .storage import os_error, output_directory, safe_name, save, supplied_name
from .streams import assemble, mux
from .transfer import Seed, Transfer
from .urls import origin, validate_url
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


def _session(root: Path, requested: str) -> Session | None:
    path = root / "state" / "session.toml"
    if not path.is_file():
        return None
    try:
        with path.open("rb") as file:
            config = tomllib.loads(file.read(8193).decode("utf-8"))
        token = config["bearer_token"]
        endpoint = origin(validate_url(config["origin"]))
        if (
            endpoint[0] != "https"
            or not isinstance(token, str)
            or not 0 < len(token) <= 4096
            or not all(33 <= ord(c) <= 126 for c in token)
        ):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, DropError) as error:
        raise DropError(
            Exit.RESTRICTED, "The optional local session configuration is invalid."
        ) from error
    return Session(endpoint, f"Bearer {token}") if endpoint == origin(requested) else None


def run(command: Command) -> int:
    return run_at(command, known_folder("LocalAppData") / "Dropcord")


def run_at(command: Command, root: Path, *, fixture=None) -> int:
    try:
        if command.mode is Mode.CLEAN:
            result = Cache(root).sweep(Clipboard(), full=True)
            print(f"Reclaimed {result.files} files ({result.bytes:,} bytes).")
            if result.deferred:
                print(
                    "Some files were deferred because their references or ownership could not be confirmed."
                )
            return 0
        if command.directory is not None:
            output_directory(command.directory, root)
        return asyncio.run(_run(command, root, fixture=fixture))
    except TimeoutError as error:
        raise DropError(Exit.NETWORK, "The job exceeded its overall time limit.") from error
    except sqlite3.Error as error:
        raise DropError(Exit.STORAGE, "The managed storage registry was unavailable.") from error


async def _run(command: Command, root: Path, *, fixture=None) -> int:
    print("Resolving media...", flush=True)
    trace("accepted one explicit URL argument")
    timeout = _number_setting("DROPCORD_HTTP_TIMEOUT", 15, 1, 120)
    job_timeout = _number_setting("DROPCORD_JOB_TIMEOUT", 1800, 5, 12 * 3600)
    session = _session(root, command.url)
    async with (
        asyncio.timeout(job_timeout),
        Http(timeout=timeout, fixture=fixture, session=session) as http,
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
                trace("refreshing a stale or unavailable candidate once")
    raise DropError(Exit.INTERNAL, "The media job did not finish.")


def _progress(received: int, expected: int | None) -> None:
    if sys.stderr.isatty():
        value = (
            f"{min(received * 100 // expected, 100)}%"
            if expected
            else f"{received / 1048576:.1f} MiB"
        )
        print(f"\rDownloading: {value:<16}", file=sys.stderr, end="", flush=True)


async def _deliver(
    http: Http, choice: Discovery, command: Command, job: Job, clipboard: Clipboard | None
) -> int:
    items = choice.result.items
    if command.mode is Mode.COPY and any(item.kind is Kind.VIDEO for item in items):
        raise DropError(Exit.CLIPBOARD, _VIDEO_COPY_ERROR)
    semaphore = asyncio.Semaphore(3)
    stop = asyncio.Event()
    job.state("DOWNLOADING")

    async def prepare(item: Item, seed: Seed | None) -> Prepared | DropError:
        async with semaphore:
            if stop.is_set():
                return DropError(Exit.NO_MEDIA, "Skipped after a source restriction or rate limit.")
            try:
                return await _prepare(http, item, job, seed, len(items) == 1)
            except DropError as error:
                if error.stops_discovery:
                    stop.set()
                return error

    try:
        results = await asyncio.gather(
            *(
                prepare(item, choice.seed if index == 0 else None)
                for index, item in enumerate(items)
            )
        )
    finally:
        if sys.stderr.isatty() and len(items) == 1:
            print("\r" + " " * 32 + "\r", end="", file=sys.stderr)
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
                DropError(
                    Exit.PARTIAL, "The collection could not be prepared for clipboard delivery."
                ),
            )
        if clipboard is None:
            raise DropError(Exit.CLIPBOARD, "The native clipboard requires Windows.")
        bitmap = (
            await asyncio.to_thread(dibv5, valid[0].file)
            if len(valid) == 1 and valid[0].media.kind is Kind.IMAGE
            else None
        )
        paths = job.pin([(item.file, item.name, item.media.kind) for item in valid])
        native = clipboard.publish(paths, bitmap)
        print(f"Copied {len(paths)} {'file' if len(paths) == 1 else 'files'} to clipboard.")
        if bitmap and not native:
            print("The original file is available for pasting.")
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
            print(f"Saved: {actual}")
            _credit(result.candidate)
    if saved < len(items):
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
            print(f"Error: item {index}: {result}", file=sys.stderr)


async def _prepare(http: Http, item: Item, job: Job, seed: Seed | None, progress: bool) -> Prepared:
    error = DropError(Exit.NO_MEDIA, "No usable representation was available for this item.")
    for number, option in enumerate(item.ranked(), 1):
        trace(f"selected representation {number}, type {option.kind}, protocol {option.protocol}")
        try:
            if option.expires and time.time() >= option.expires:
                raise DropError(Exit.EXPIRED, "The selected media reference has expired.")
            path = job.directory / uuid4().hex
            if option.protocol is Protocol.FILE:
                file = await Transfer(
                    http, path.with_suffix(".part"), _progress if progress else None
                ).fetch(option.url, seed)
                seed = None
                if option.audio_url:
                    audio = await Transfer(http, path.with_suffix(".audio")).fetch(option.audio_url)
                    await validate(file, Kind.VIDEO)
                    await validate(audio, Kind.AUDIO)
                    print("Combining the original video and audio streams.")
                    file = await mux(file, audio, path.with_suffix(".mkv"))
            else:
                print("Assembling the original media streams.")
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
            trace("transfer completed, validating the media")
            expected = item.kind if item.kind is not Kind.UNKNOWN else Kind.UNKNOWN
            media = await validate(file, expected)
            if option.audio_codec and media.kind is Kind.VIDEO and not media.audio_codec:
                raise DropError(
                    Exit.INVALID_MEDIA, "The video is missing its advertised audio stream."
                )
            trace(f"validated {media.kind} in {media.extension}")
            return Prepared(file, media, option)
        except DropError as failure:
            if failure.stops_discovery:
                raise
            error = failure
            trace(f"representation failed, code {error.code}")
        except (OSError, httpx.TransportError) as failure:
            error = (
                os_error(failure, Exit.STORAGE)
                if isinstance(failure, OSError)
                else DropError(Exit.NETWORK, "The media transfer was interrupted.")
            )
            if error.stops_discovery:
                raise error from failure
    raise error


def _credit(option: Candidate) -> None:
    labels = [label for label in (text(option.credit), text(option.license)) if label]
    if labels:
        print(" | ".join(labels))


def describe(result: Resolution) -> None:
    print(f"Source: {result.source}")
    for index, item in enumerate(result.items, 1):
        if result.collection:
            print(f"Item {index}")
        for option in item.ranked():
            words = [option.kind.value, option.container.upper() or option.protocol.value.upper()]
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
            print("  " + " | ".join(words + ([title] if title else [])))
            _credit(option)
