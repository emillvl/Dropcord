import ctypes
import os
import struct
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from ctypes import wintypes as win
from pathlib import Path

from PIL import Image

from .errors import DropError, Exit

CF_HDROP = 15
CF_DIBV5 = 17


def dropfiles(paths: Sequence[Path]) -> bytes:
    if (
        not paths
        or len(paths) > 200
        or any(not path.is_absolute() or "\x00" in str(path) for path in paths)
    ):
        raise DropError(Exit.CLIPBOARD, "Dropcord couldn't create a valid clipboard file list.")
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + ("\0".join(map(str, paths)) + "\0\0").encode(
        "utf-16-le"
    )


def dibv5(path: Path) -> bytes | None:
    try:
        with Image.open(path) as source:
            width, height = source.size
            if getattr(source, "is_animated", False) or width * height > 4_000_000:
                return None
            with source.convert("RGBA") as image:
                pixels = image.tobytes("raw", "BGRA")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    header = bytearray(124)
    struct.pack_into("<IiiHHII", header, 0, 124, width, -height, 1, 32, 3, len(pixels))
    struct.pack_into("<IIIII", header, 40, 0xFF0000, 0xFF00, 0xFF, 0xFF000000, 0x73524742)
    struct.pack_into("<I", header, 108, 4)
    return bytes(header) + pixels


class Clipboard:
    def __init__(self):
        if os.name != "nt":
            raise DropError(Exit.CLIPBOARD, "Copying files to the clipboard requires Windows.")
        user = ctypes.WinDLL("user32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        self.open = self._api(user, "OpenClipboard", win.BOOL, win.HWND)
        self.close = self._api(user, "CloseClipboard", win.BOOL)
        self.empty = self._api(user, "EmptyClipboard", win.BOOL)
        self.has_format = self._api(user, "IsClipboardFormatAvailable", win.BOOL, win.UINT)
        self.get = self._api(user, "GetClipboardData", win.HANDLE, win.UINT)
        self.set = self._api(user, "SetClipboardData", win.HANDLE, win.UINT, win.HANDLE)
        self.register = self._api(user, "RegisterClipboardFormatW", win.UINT, win.LPCWSTR)
        self.window = self._api(
            user,
            "CreateWindowExW",
            win.HWND,
            win.DWORD,
            win.LPCWSTR,
            win.LPCWSTR,
            win.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            win.HWND,
            win.HMENU,
            win.HINSTANCE,
            ctypes.c_void_p,
        )
        self.destroy = self._api(user, "DestroyWindow", win.BOOL, win.HWND)
        self.allocate = self._api(kernel, "GlobalAlloc", win.HGLOBAL, win.UINT, ctypes.c_size_t)
        self.lock = self._api(kernel, "GlobalLock", ctypes.c_void_p, win.HGLOBAL)
        self.unlock = self._api(kernel, "GlobalUnlock", win.BOOL, win.HGLOBAL)
        self.free = self._api(kernel, "GlobalFree", win.HGLOBAL, win.HGLOBAL)
        self.query = self._api(
            shell, "DragQueryFileW", win.UINT, win.HANDLE, win.UINT, win.LPWSTR, win.UINT
        )

    @staticmethod
    def _api(library, name, result, *arguments):
        function = getattr(library, name)
        function.argtypes = arguments
        function.restype = result
        return function

    @contextmanager
    def opened(self, owner=None, attempts: int = 1) -> Iterator[None]:
        for index in range(attempts):
            if self.open(owner):
                break
            if index < attempts - 1:
                time.sleep(0.025 * (index + 1))
        else:
            raise DropError(
                Exit.CLIPBOARD,
                "Windows couldn't open the clipboard. Try again in a moment.",
            )
        try:
            yield
        finally:
            self.close()

    @contextmanager
    def references(self) -> Iterator[list[Path]]:
        # Keep the clipboard open while checking which files can be deleted.
        with self.opened():
            if not self.has_format(CF_HDROP):
                yield []
                return
            data = self.get(CF_HDROP)
            if not data:
                raise DropError(Exit.CLIPBOARD, "Dropcord couldn't read the clipboard file list.")
            count = self.query(data, 0xFFFFFFFF, None, 0)
            if not 0 < count <= 4096:
                raise DropError(Exit.CLIPBOARD, "Dropcord couldn't read the clipboard file list.")
            paths = []
            for index in range(count):
                length = self.query(data, index, None, 0)
                if not 0 < length <= 32767:
                    raise DropError(Exit.CLIPBOARD, "Dropcord couldn't read a clipboard file path.")
                buffer = ctypes.create_unicode_buffer(length + 1)
                if self.query(data, index, buffer, length + 1) != length:
                    raise DropError(Exit.CLIPBOARD, "Dropcord couldn't read a clipboard file path.")
                path = Path(buffer.value)
                if not path.is_absolute():
                    raise DropError(Exit.CLIPBOARD, "Dropcord couldn't read a clipboard file path.")
                paths.append(path)
            yield paths

    def _allocate(self, payload: bytes):
        handle = self.allocate(0x0002, len(payload))
        if not handle:
            raise DropError(Exit.CLIPBOARD, "Windows couldn't reserve memory for the clipboard.")
        destination = self.lock(handle)
        if not destination:
            self.free(handle)
            raise DropError(Exit.CLIPBOARD, "Windows couldn't access the clipboard memory.")
        try:
            ctypes.memmove(destination, payload, len(payload))
        finally:
            self.unlock(handle)
        return handle

    def publish(self, paths: Sequence[Path], bitmap: bytes | None = None) -> bool:
        buffers = [(CF_HDROP, dropfiles(paths))]
        if bitmap:
            buffers.append((CF_DIBV5, bitmap))
        for name, value in (
            ("Preferred DropEffect", 1),
            ("CanIncludeInClipboardHistory", 0),
            ("CanUploadToCloudClipboard", 0),
        ):
            format_id = self.register(name)
            if format_id:
                buffers.append((format_id, struct.pack("<I", value)))

        memory = {}
        owner = None
        picture_set = False
        try:
            for format_id, content in buffers:
                memory[format_id] = self._allocate(content)
            owner = self.window(0, "STATIC", "Dropcord", 0, 0, 0, 0, 0, None, None, None, None)
            if not owner:
                raise DropError(
                    Exit.CLIPBOARD, "Windows couldn't create the window needed to copy files."
                )
            with self.opened(owner, attempts=8):
                if not self.empty():
                    raise DropError(
                        Exit.CLIPBOARD, "Windows couldn't clear the clipboard to copy the files."
                    )
                if not self.set(CF_HDROP, memory[CF_HDROP]):
                    raise DropError(
                        Exit.CLIPBOARD,
                        "Windows cleared the clipboard and then failed to copy the files.",
                    )
                del memory[CF_HDROP]
                for format_id, handle in list(memory.items()):
                    if self.set(format_id, handle):
                        del memory[format_id]
                        picture_set |= format_id == CF_DIBV5
        finally:
            for handle in memory.values():
                self.free(handle)
            if owner:
                self.destroy(owner)
        return picture_set
