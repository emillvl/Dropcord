import ctypes
import os
import sys
from ctypes import wintypes
from enum import StrEnum
from typing import TextIO


class Color(StrEnum):
    PRODUCT = "1;97"
    SUBTITLE = "90"
    HEADING = "36"
    COMMAND = "97"
    OPTION = "94"
    DESCRIPTION = "37"
    SUCCESS = "32"
    WARNING = "33"
    ERROR = "31"


def supports_color(stream: TextIO) -> bool:
    if not stream.isatty() or os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    if os.name != "nt":
        return bool(os.environ.get("TERM"))

    from msvcrt import get_osfhandle

    try:
        handle = get_osfhandle(stream.fileno())
    except (OSError, ValueError):
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_mode = kernel.GetConsoleMode
    get_mode.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    get_mode.restype = wintypes.BOOL
    set_mode = kernel.SetConsoleMode
    set_mode.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    set_mode.restype = wintypes.BOOL
    mode = wintypes.DWORD()
    if not get_mode(handle, ctypes.byref(mode)):
        return False
    # Windows requires processed output alongside virtual terminal processing.
    return (mode.value & 0x0005) == 0x0005 or bool(set_mode(handle, mode.value | 0x0005))


def styled(value: str, color: Color, enabled: bool) -> str:
    return f"\x1b[{color}m{value}\x1b[0m" if enabled else value


def line(value: str, color: Color | None = None, *, file: TextIO | None = None) -> None:
    stream = sys.stdout if file is None else file
    if color is not None:
        value = styled(value, color, supports_color(stream))
    print(value, file=stream, flush=True)


def trace(value: str) -> None:
    if os.environ.get("DROPCORD_DIAGNOSTICS") == "1":
        line(f"Diagnostic: {value}", file=sys.stderr)


class DownloadProgress:
    def __init__(self, stream: TextIO):
        self.stream = stream
        self.active = False

    def update(self, received: int, expected: int | None) -> None:
        value = (
            f"{min(received * 100 // expected, 100)}%"
            if expected
            else f"{received / 1048576:.1f} MiB"
        )
        self.active = True
        print(f"\rDownloading {value:<16}", file=self.stream, end="", flush=True)

    def finish(self) -> None:
        if self.active:
            print(file=self.stream, flush=True)
            self.active = False
