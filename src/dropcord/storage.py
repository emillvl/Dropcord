import errno
import os
import re
import shutil
import tempfile
import unicodedata
from email import policy
from email.parser import Parser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .errors import DropError, Exit

_INVALID = re.compile(r'[<>:"/\\|?*]')
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])\Z", re.I)
_SPACE_MARGIN = 8 * 1024 * 1024


def safe_name(name: str, extension: str) -> str:
    name = unicodedata.normalize("NFC", str(name))
    name = "".join(c for c in name if unicodedata.category(c) not in {"Cc", "Cf", "Cs"})
    name = _INVALID.sub("_", name).strip(" .")
    stem = name.rpartition(".")[0] if "." in name and len(name.rpartition(".")[2]) <= 6 else name
    stem = stem.rstrip(" .") or "media"
    if _DEVICE.fullmatch(stem.split(".", 1)[0].rstrip(" ")):
        stem = "_" + stem
    # Limit UTF-16 code units and leave room for numbering and extensions.
    stem = stem.encode("utf-16-le")[:320].decode("utf-16-le", "ignore").rstrip(" .") or "media"
    return f"{stem}.{extension}"


def supplied_name(url: str, disposition: str | None = None) -> str:
    if (
        disposition
        and len(disposition) <= 4096
        and "\r" not in disposition
        and "\n" not in disposition
    ):
        message = Parser(policy=policy.default).parsestr(f"Content-Disposition: {disposition}\n\n")
        if name := message.get_filename():
            return str(name)
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1], errors="replace") or "media"


def stable_identity(stat: os.stat_result) -> str:
    return f"{stat.st_dev}:{stat.st_ino}" if stat.st_ino else ""


def reparse(stat: os.stat_result) -> bool:
    return bool(getattr(stat, "st_file_attributes", 0) & 0x400)


def enough_space(directory: Path, length: int) -> None:
    if shutil.disk_usage(directory).free < length + _SPACE_MARGIN:
        raise DropError(Exit.STORAGE, "There isn't enough disk space for this file.")


def os_error(error: OSError, code: Exit) -> DropError:
    if error.errno in {errno.ENOSPC, errno.EDQUOT} or getattr(error, "winerror", 0) in {39, 112}:
        return DropError(Exit.STORAGE, "There isn't enough disk space for this file.")
    message = (
        "Windows couldn't write to the output folder."
        if code is Exit.DESTINATION
        else "Windows couldn't write to the Dropcord cache."
    )
    return DropError(code, message)


def output_directory(directory: Path, managed: Path, *, create: bool = False) -> Path:
    try:
        if os.name == "nt":
            if os.path.isreserved(directory) or str(directory).startswith(("\\\\?\\", "\\\\.\\")):
                raise DropError(
                    Exit.DESTINATION, "Choose a Windows output folder with a regular path."
                )
        destination = directory.resolve()
        if destination.is_relative_to(managed.resolve()):
            raise DropError(Exit.DESTINATION, "Choose an output folder outside the Dropcord cache.")
        if create:
            destination.mkdir(parents=True, exist_ok=True)
            if destination.resolve() != destination:
                raise DropError(
                    Exit.DESTINATION,
                    "The output folder changed while Dropcord was preparing the file.",
                )
        return destination
    except OSError as error:
        raise os_error(error, Exit.DESTINATION) from error


def finalize(temporary: Path, directory: Path, name: str) -> Path:
    # A Windows rename preserves existing files. Other platforms use a hard link.
    stem, extension = os.path.splitext(name)
    for index in range(1, 10001):
        next_name = name if index == 1 else f"{stem} ({index}){extension}"
        target = directory / next_name
        try:
            if os.name == "nt":
                temporary.rename(target)
            else:
                os.link(temporary, target)
                temporary.unlink()
        except FileExistsError:
            continue
        return target
    raise DropError(
        Exit.DESTINATION, "Couldn't find an unused filename. Choose another output folder."
    )


def save(file: Path, directory: Path, name: str, managed: Path) -> Path:
    directory = output_directory(directory, managed, create=True)
    temporary = None
    try:
        enough_space(directory, file.stat().st_size)
        with (
            file.open("rb") as source,
            tempfile.NamedTemporaryFile(
                prefix=".dropcord-", suffix=".part", dir=directory, delete=False
            ) as output,
        ):
            temporary = Path(output.name)
            shutil.copyfileobj(source, output, 1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        return finalize(temporary, directory, name)
    except OSError as error:
        raise os_error(error, Exit.DESTINATION) from error
    finally:
        if temporary:
            # Remove only the private .part file.
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
