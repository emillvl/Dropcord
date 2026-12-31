import ctypes
import os
from ctypes import wintypes
from pathlib import Path
from uuid import UUID

from .errors import DropError, Exit
from .model import Kind

_FOLDERS = {
    "Pictures": UUID("33E28130-4E1E-4676-835A-98395C3BC3BB"),
    "Videos": UUID("18989B1D-99B5-455B-841C-AB7C74E4DDFC"),
    "Music": UUID("4BD8D571-6D19-48D3-BE97-422220080E43"),
    "Downloads": UUID("374DE290-123F-4565-9164-39C4925E467B"),
    "LocalAppData": UUID("F1B32785-6FBA-4FCF-9D55-7B8E7F157091"),
}


def known_folder(name: str) -> Path:
    if os.name != "nt":
        raise DropError(Exit.DESTINATION, "Choosing a default Windows folder requires Windows.")
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(_FOLDERS[name].bytes_le)
    path = ctypes.c_void_p()
    get = ctypes.WinDLL("shell32").SHGetKnownFolderPath
    get.argtypes = (
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.HANDLE,
        ctypes.POINTER(ctypes.c_void_p),
    )
    get.restype = ctypes.c_long
    free = ctypes.WinDLL("ole32").CoTaskMemFree
    free.argtypes = (ctypes.c_void_p,)
    free.restype = None
    try:
        # KF_FLAG_DONT_VERIFY also returns the configured path for a missing folder.
        if get(guid, 0x4000, None, ctypes.byref(path)) < 0 or not path:
            raise DropError(
                Exit.DESTINATION, f"Windows couldn't find the configured {name} folder."
            )
        return Path(ctypes.wstring_at(path))
    finally:
        free(path)


def media_folder(kind: Kind) -> Path:
    return known_folder(
        {
            Kind.IMAGE: "Pictures",
            Kind.ANIMATION: "Pictures",
            Kind.VIDEO: "Videos",
            Kind.AUDIO: "Music",
        }.get(kind, "Downloads")
    )
