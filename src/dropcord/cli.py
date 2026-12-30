import sys
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .errors import DropError, Exit
from .urls import input_url

HELP = """Dropcord saves media you have permission to download.

Usage
  drop "<url>"
  drop "<url>" --copy
  drop "<url>" --out "<directory>"
  drop "<url>" --info
  drop --clean
  drop --help

Examples
  drop "https://example.org/photo.jpg" --copy
  drop "https://example.org/video.mp4" --out ".\\Media"

Quote the complete URL. Use default save or --out for videos.
--info inspects available media. --clean reclaims eligible cache files.
"""


class Mode(StrEnum):
    SAVE = "save"
    COPY = "copy"
    INFO = "info"
    CLEAN = "clean"
    HELP = "help"


@dataclass(frozen=True, slots=True)
class Command:
    mode: Mode
    raw_url: str = ""
    url: str = ""
    directory: Path | None = None


def parse(args: Sequence[str]) -> Command:
    match tuple(args):
        case ("--help",):
            return Command(Mode.HELP)
        case ("--clean",):
            return Command(Mode.CLEAN)
        case (raw, "--copy") if not raw.startswith("-"):
            return Command(Mode.COPY, raw, input_url(raw))
        case (raw, "--info") if not raw.startswith("-"):
            return Command(Mode.INFO, raw, input_url(raw))
        case (raw, "--out", folder) if (
            not raw.startswith("-") and folder and not folder.startswith("--")
        ):
            return Command(Mode.SAVE, raw, input_url(raw), Path(folder))
        case (raw,) if not raw.startswith("-"):
            return Command(Mode.SAVE, raw, input_url(raw))
        case _:
            raise DropError(Exit.USAGE, "Supply exactly one URL and choose one command form.")


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if reconfigure := getattr(stream, "reconfigure", None):
            reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        command = parse(sys.argv[1:] if argv is None else argv)
    except DropError as error:
        print(f"Error: {error}\nUsage: run drop --help for the six command forms.", file=sys.stderr)
        return error.code
    if command.mode is Mode.HELP:
        print(HELP, end="")
        return 0

    try:
        from .app import run

        return run(command)
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return Exit.CANCELLED
    except DropError as error:
        print(f"Error: {error}", file=sys.stderr)
        return error.code
    except OSError:
        print("Error: a required local file or system resource is unavailable.", file=sys.stderr)
        return Exit.STORAGE
    except Exception:
        print("Error: an unexpected internal failure occurred.", file=sys.stderr)
        return Exit.INTERNAL
