import sys
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .errors import DropError, Exit
from .terminal import Color, line, styled, supports_color, trace
from .urls import input_url

COMMANDS = (
    ('drop "<url>"', "Download to your default media folder."),
    ('drop "<url>" --copy', "Download and copy supported files to the clipboard."),
    ('drop "<url>" --out "<directory>"', "Download to the folder you specify."),
    ('drop "<url>" --info', "Show media details without saving a file."),
    ("drop --clean", "Remove expired files from Dropcord's cache."),
    ("drop --help", "Show this help."),
)

EXAMPLES = (
    'drop "https://example.com/video.mp4"',
    'drop "https://example.com/photo.jpg" --copy',
    r'drop "https://example.com/video.mp4" --out "D:\Media"',
)

NOTES = (
    "Put double quotes around the complete URL.",
    "Default saves use your Windows Pictures, Videos, or Music folder.",
    "Save videos and collections containing video with a download command.",
    "You can paste copied files after closing Dropcord.",
)


def _help() -> str:
    enabled = supports_color(sys.stdout)

    def command(value: str) -> str:
        return " ".join(
            styled(part, Color.OPTION if part.startswith("--") else Color.COMMAND, enabled)
            for part in value.split(" ")
        )

    width = max(len(form) for form, _ in COMMANDS)
    rows = [
        "  "
        + command(form)
        + " " * (width - len(form) + 2)
        + styled(description, Color.DESCRIPTION, enabled)
        for form, description in COMMANDS
    ]
    return "\n".join(
        [
            styled("Dropcord", Color.PRODUCT, enabled),
            styled("Universal Media Downloader", Color.SUBTITLE, enabled),
            "",
            styled("Usage", Color.HEADING, enabled),
            "  " + command('drop "<url>" [option]'),
            "",
            styled("Commands", Color.HEADING, enabled),
            *rows,
            "",
            styled("Examples", Color.HEADING, enabled),
            *("  " + command(example) for example in EXAMPLES),
            "",
            styled("Notes", Color.HEADING, enabled),
            *("  " + styled(note, Color.DESCRIPTION, enabled) for note in NOTES),
        ]
    )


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
            raise DropError(Exit.USAGE, _usage_error(args))


def _usage_error(args: Sequence[str]) -> str:
    if not args:
        return "Enter a media URL."
    if args[0] in {"--copy", "--info", "--out"}:
        return f"Put the URL before {args[0]}."
    if args[0] in {"--clean", "--help"}:
        return f"Use {args[0]} on its own."
    if args[0].startswith("-"):
        return "Unknown option."
    if args[1] == "--out" and (len(args) == 2 or not args[2] or args[2].startswith("--")):
        return 'Specify a folder after --out, such as --out "D:\\Media".'
    if args[1] not in {"--copy", "--info", "--out"}:
        return "Unknown option." if args[1].startswith("-") else "Enter one URL per command."
    return "Choose one option per URL."


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if reconfigure := getattr(stream, "reconfigure", None):
            reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        command = parse(sys.argv[1:] if argv is None else argv)
    except DropError as error:
        line(f"Error: {error}", Color.ERROR, file=sys.stderr)
        line("Usage: Run drop --help for commands.", file=sys.stderr)
        return error.code
    if command.mode is Mode.HELP:
        line(_help())
        return 0

    try:
        from .app import run

        return run(command)
    except KeyboardInterrupt:
        line("Cancelled.", file=sys.stderr)
        return Exit.CANCELLED
    except DropError as error:
        line(f"Error: {error}", Color.ERROR, file=sys.stderr)
        return error.code
    except OSError as error:
        trace(f"Local I/O error {getattr(error, 'winerror', None) or error.errno}.")
        line(
            "Error: Couldn't access a required file or system resource.",
            Color.ERROR,
            file=sys.stderr,
        )
        return Exit.STORAGE
    except Exception as error:
        trace(f"Internal error ({type(error).__name__}).")
        line("Error: Dropcord hit an internal error.", Color.ERROR, file=sys.stderr)
        return Exit.INTERNAL
