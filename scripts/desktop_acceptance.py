"""Check Windows save and copy with permitted media."""

import ctypes
import hashlib
import json
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

from release import environment

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "https://images-assets.nasa.gov/image/as11-40-5903/as11-40-5903~medium.jpg"
VIDEO = "https://mdn.github.io/shared-assets/videos/flower.mp4"
REJECTED = "http://127.0.0.1:1/media.png"
CF_TEXT = 13
URL_A = "https://example.org/clipboard-source-a.png"


def clipboard_formats(clipboard) -> set[int]:
    user = ctypes.WinDLL("user32", use_last_error=True)
    enum = user.EnumClipboardFormats
    enum.argtypes = [ctypes.c_uint]
    enum.restype = ctypes.c_uint
    formats = set()
    with clipboard.opened():
        index = enum(0)
        while index:
            formats.add(index)
            index = enum(index)
    return formats


def read_text(clipboard) -> str | None:
    with clipboard.opened():
        if not clipboard.has_format(CF_TEXT):
            return None
        handle = clipboard.get(CF_TEXT)
        address = clipboard.lock(handle)
        if not address:
            raise RuntimeError("The test could not snapshot clipboard text")
        size = ctypes.WinDLL("kernel32", use_last_error=True).GlobalSize
        size.argtypes = [ctypes.c_void_p]
        size.restype = ctypes.c_size_t
        try:
            count = size(handle) // 2
            if not 0 < count <= 1024 * 1024:
                raise RuntimeError("The existing clipboard text exceeds the backup limit")
            return ctypes.wstring_at(address, count).partition("\0")[0]
        finally:
            clipboard.unlock(handle)


def write_text(clipboard, value: str | None):
    owner = clipboard.window(
        0, "STATIC", "Dropcord acceptance", 0, 0, 0, 0, 0, None, None, None, None
    )
    if not owner:
        raise RuntimeError("The test could not create a clipboard owner")
    handle = None
    try:
        if value is not None:
            handle = clipboard._allocate((value + "\0").encode("utf-16-le"))
        with clipboard.opened(owner, attempts=8):
            if not clipboard.empty() or handle and not clipboard.set(CF_TEXT, handle):
                raise RuntimeError("The test could not put text in the Windows clipboard")
            handle = None
    finally:
        if handle:
            clipboard.free(handle)
        clipboard.destroy(owner)


def file_hash(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify(distribution: Path, work: Path, wait_for_paste: bool, replace_clipboard: bool = False):
    sys.path.insert(0, str(ROOT / "src"))
    from dropcord.clipboard import CF_DIBV5, Clipboard
    from dropcord.windows import known_folder

    executable = distribution / "bin" / "drop.exe"
    launcher = distribution / "Dropcord.cmd"
    clipboard = Clipboard()
    restore_text = clipboard_formats(clipboard) <= {1, 7, 13, 16}
    if not restore_text and not replace_clipboard:
        raise RuntimeError(
            "The clipboard contains data this test can't restore. Copy plain text before running it."
        )
    original = read_text(clipboard) if restore_text else None
    env = environment()
    evidence = {"build_sha256": file_hash(executable), "commands": []}
    temporary_outputs = []

    def command(args, expected=0):
        started = time.perf_counter()
        result = subprocess.run(
            [executable, *args],
            cwd=work,
            env=env,
            input="https://example.org/not-input\n",
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=70,
        )
        evidence["commands"].append(
            {
                "args": args,
                "exit": result.returncode,
                "expected": expected,
                "elapsed_s": round(time.perf_counter() - started, 4),
                "stdout": result.stdout.strip(),
                "stderr": result.stderr.strip(),
            }
        )
        if result.returncode != expected:
            raise RuntimeError(
                f"{args}: expected {expected}, saw {result.returncode}. {result.stderr}"
            )
        return result.stdout

    def path_from(output):
        return Path(
            next(
                line.removeprefix("Saved: ")
                for line in output.splitlines()
                if line.startswith("Saved: ")
            )
        )

    def one_file():
        with clipboard.references() as paths:
            if len(paths) != 1 or not paths[0].is_file():
                raise RuntimeError("The exited command did not leave a usable CF_HDROP path")
            return paths[0]

    try:
        write_text(clipboard, URL_A)
        shell = env["COMSPEC"]
        with subprocess.Popen(
            f'"{shell}" /d /v:off /s /c ""{launcher}""',
            executable=shell,
            cwd=work,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as session:
            time.sleep(0.65)
            if session.poll() is not None or read_text(clipboard) != URL_A:
                raise RuntimeError("The launcher did not stay idle with a URL on the clipboard")
            output, errors = session.communicate(
                b"drop\r\ndrop --copy\r\ndrop --help\r\nexit\r\n", timeout=15
            )
            assert (
                b"Dropcord ready" in output
                and errors.count(b"Usage") == 2
                and b"Finding media" not in output
            )
        assert read_text(clipboard) == URL_A
        command([IMAGE, "--info"])
        assert read_text(clipboard) == URL_A
        command([REJECTED, "--copy"], 4)
        assert read_text(clipboard) == URL_A
        image_default = path_from(command([IMAGE]))
        temporary_outputs.append(image_default)
        assert image_default.parent == known_folder("Pictures") and read_text(clipboard) == URL_A
        video_default = path_from(command([VIDEO]))
        temporary_outputs.append(video_default)
        assert video_default.parent == known_folder("Videos") and read_text(clipboard) == URL_A
        image_sha = file_hash(image_default)
        video_sha = file_hash(video_default)
        evidence["image_sha256"] = image_sha
        evidence["video_sha256"] = video_sha
        picture_names = set(image_default.parent.iterdir())
        custom = path_from(command([IMAGE, "--out", "Unicode Çiçek 測試"]))
        assert custom.parent == work / "Unicode Çiçek 測試" and file_hash(custom) == image_sha
        video_names = set(video_default.parent.iterdir())
        command([VIDEO, "--copy"], 10)
        assert "Can't copy videos to the clipboard." in evidence["commands"][-1]["stderr"]
        assert read_text(clipboard) == URL_A and set(video_default.parent.iterdir()) == video_names
        command([IMAGE, "--copy"])
        image_cache = one_file()
        assert file_hash(image_cache) == image_sha and clipboard.has_format(CF_DIBV5)
        assert set(image_default.parent.iterdir()) == picture_names
        with clipboard.opened():
            command(["--clean"])
            assert image_cache.is_file()
        command(["--clean"])
        assert file_hash(one_file()) == image_sha
        evidence["image_cache"] = str(image_cache)
        signal = work / "paste-complete"
        if wait_for_paste:
            print(f"Paste ready. Evidence directory: {work}", flush=True)
            deadline = time.monotonic() + 240
            while not signal.exists() and time.monotonic() < deadline:
                time.sleep(0.3)
            if not signal.exists():
                raise RuntimeError("The desktop paste marker was not received before timeout")
            pasted = work / "Explorer" / image_cache.name
            if signal.read_text(encoding="ascii").strip() == "paint-only":
                evidence["explorer"] = "pending"
            else:
                assert pasted.is_file() and file_hash(pasted) == image_sha
                evidence["explorer_sha256"] = file_hash(pasted)
    finally:
        if restore_text:
            write_text(clipboard, original)
        for path in temporary_outputs:
            with suppress(OSError):
                path.unlink()
        (work / "windows-results.json").write_text(
            json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(json.dumps(evidence, ensure_ascii=True))


if __name__ == "__main__":
    verify(
        Path(sys.argv[1]).resolve(strict=True),
        Path(sys.argv[2]).resolve(strict=True),
        "--wait-for-paste" in sys.argv[3:],
        "--replace-clipboard" in sys.argv[3:],
    )
