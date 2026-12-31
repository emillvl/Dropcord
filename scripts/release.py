"""Stage the portable layout, verify it, and write a deterministic ZIP."""

import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
DOCS = (
    "README.md",
    "LICENSE",
    "docs/ACCEPTANCE.md",
    "docs/COMPATIBILITY.md",
    "docs/DEPENDENCIES.md",
    "docs/PERFORMANCE.md",
    "docs/RELEASE_NOTES.md",
)
REQUIRED = (
    "Dropcord.cmd",
    "bin/drop.exe",
    "bin/_internal/python313.dll",
    "bin/_internal/ffmpeg/ffmpeg.exe",
    "bin/_internal/ffmpeg/ffprobe.exe",
    "bin/_internal/chromium/chrome-headless-shell.exe",
    "bin/_internal/playwright/driver/node.exe",
    "bin/_internal/certifi/cacert.pem",
    "RELEASE.json",
    "THIRD_PARTY_NOTICES/CPython.txt",
    "THIRD_PARTY_NOTICES/FFmpeg.txt",
    "THIRD_PARTY_NOTICES/Chromium.txt",
    *DOCS,
)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def notices(path: Path) -> None:
    inputs = ROOT / ".build" / "inputs"
    path.mkdir()
    shutil.copyfile(ROOT / "docs" / "DEPENDENCIES.md", path / "README.md")
    shutil.copyfile(inputs / "cpython" / "tools" / "LICENSE.txt", path / "CPython.txt")
    shutil.copyfile(next((inputs / "ffmpeg").glob("*/LICENSE.txt")), path / "FFmpeg.txt")
    shutil.copyfile(
        inputs / "chromium" / "chrome-headless-shell-win64" / "LICENSE.headless_shell",
        path / "Chromium.txt",
    )
    for line in (PACKAGING / "requirements-runtime.lock").read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        package, version = line.split()[0].split("==", 1)
        distribution = importlib.metadata.distribution(package)
        destination = path / "Python packages" / f"{package}-{version}"
        destination.mkdir(parents=True)
        metadata = distribution.read_text("METADATA")
        if metadata:
            (destination / "METADATA.txt").write_text(metadata, encoding="utf-8", newline="\n")
        for file in distribution.files or []:
            if "licenses" in file.parts or file.name.casefold().startswith(
                ("license", "copying", "notice")
            ):
                source = Path(distribution.locate_file(file))
                if len(file.parts) > 1 and source.is_file() and ".." not in file.parts:
                    target = destination.joinpath(*file.parts[1:])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
    driver = Path(sys.prefix) / "Lib" / "site-packages" / "playwright" / "driver"
    shutil.copyfile(driver / "LICENSE", path / "Node.js.txt")
    shutil.copyfile(driver / "package" / "LICENSE", path / "Playwright driver.txt")
    shutil.copyfile(
        driver / "package" / "ThirdPartyNotices.txt",
        path / "Playwright driver third-party notices.txt",
    )
    for distribution_name in ("pyinstaller",):
        distribution = importlib.metadata.distribution(distribution_name)
        for part in distribution.files or []:
            if part.name.upper().startswith(("COPYING", "LICENSE")) and not any(
                piece == ".." for piece in part.parts
            ):
                source = Path(distribution.locate_file(part))
                if source.is_file():
                    shutil.copyfile(source, path / f"{distribution_name}-{part.name}.txt")


def environment() -> dict[str, str]:
    system = Path(os.environ["SystemRoot"])
    return {
        key: value
        for key, value in os.environ.items()
        if key.upper()
        in {
            "SYSTEMROOT",
            "WINDIR",
            "SYSTEMDRIVE",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
        }
    } | {
        "PATH": f"{system / 'System32'};{system}",
        "COMSPEC": str(system / "System32" / "cmd.exe"),
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
    }


def smoke(folder: Path, work: Path) -> None:
    drop = folder / "bin" / "drop.exe"
    for relative in REQUIRED:
        if not (folder / relative).is_file():
            raise RuntimeError(f"Missing release component {relative}")
    env = environment()
    for tool in ("ffmpeg", "ffprobe"):
        result = subprocess.run(
            [drop.parent / "_internal" / "ffmpeg" / f"{tool}.exe", "-version"],
            cwd=work,
            env=env,
            capture_output=True,
            timeout=20,
        )
        if result.returncode or f"{tool} version".encode("ascii") not in result.stdout:
            raise RuntimeError(f"The packaged {tool} couldn't start (exit {result.returncode}).")
    internal = drop.parent / "_internal"
    driver = internal / "playwright" / "driver"
    check_browser = """
const { chromium } = require(process.argv[1]);
(async () => {
    const browser = await chromium.launch({
        executablePath: process.argv[2], chromiumSandbox: true,
        args: ["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    });
    try {
        const page = await browser.newPage({offline: true, serviceWorkers: "block"});
        await page.setContent('<script>document.title = "Dropcord package check"</script>');
        if ((await page.title()) !== "Dropcord package check") process.exitCode = 1;
    } finally {
        await browser.close();
    }
})().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
"""
    result = subprocess.run(
        [
            driver / "node.exe",
            "-e",
            check_browser,
            driver / "package",
            internal / "chromium" / "chrome-headless-shell.exe",
        ],
        cwd=work,
        env=env,
        capture_output=True,
        timeout=30,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"The packaged browser couldn't render a test page. {detail}")
    for args, code in ((["--help"], 0), ([], 2), (["--copy"], 2), (["--version"], 2)):
        result = subprocess.run(
            [drop, *args],
            cwd=work,
            env=env,
            input=b"https://example.org/not-input\r\n",
            capture_output=True,
            timeout=20,
        )
        output = result.stdout + result.stderr
        if result.returncode != code or b"Usage" not in output or b"\x1b" in output:
            raise RuntimeError(
                f"The packaged command failed the redirected output check for {args}."
            )
    # Check that a local drop.exe cannot shadow the bundled command.
    conflict = work / "drop.exe"
    conflict.write_bytes(b"Not an executable")
    launcher = folder / "Dropcord.cmd"
    os_command = env["COMSPEC"]
    result = subprocess.run(
        f'"{os_command}" /d /v:off /s /c ""{launcher}""',
        executable=os_command,
        cwd=work,
        env=env,
        input=b"drop --help\r\nexit\r\n",
        capture_output=True,
        timeout=20,
    )
    if (
        result.returncode
        or b"Dropcord ready." not in result.stdout
        or b"Usage" not in result.stdout
    ):
        raise RuntimeError(
            "The launcher couldn't run its bundled drop.exe from the relocated package."
        )


def inventory(folder: Path) -> list[Path]:
    return sorted(file for file in folder.rglob("*") if file.is_file())


def zip_release(folder: Path, archive: Path, stage: Path):
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=6) as output:
        for path in inventory(folder):
            entry = ZipInfo(
                f"{folder.name}/{path.relative_to(folder).as_posix()}", (2026, 12, 30, 0, 0, 0)
            )
            entry.compress_type = ZIP_DEFLATED
            entry.compress_level = 9
            entry.create_system = 0
            with (
                path.open("rb") as source,
                output.open(entry, "w", force_zip64=True) as destination,
            ):
                shutil.copyfileobj(source, destination, 1024 * 1024)
    with ZipFile(archive) as result:
        prefix = folder.name + "/"
        names = result.namelist()
        expected = {prefix + file.relative_to(folder).as_posix() for file in inventory(folder)}
        if len(names) != len(expected) or set(names) != expected or result.testzip():
            raise RuntimeError(
                "The ZIP contents didn't match the staged files or failed the CRC check."
            )
        for name in names:
            item = Path(name)
            if any(
                part
                in {
                    ".git",
                    ".venv",
                    "__pycache__",
                    "session.toml",
                    "registry.sqlite",
                    "cookies.txt",
                }
                for part in item.parts
            ):
                raise RuntimeError(f"Unexpected file in the release ZIP: {name}")
        unpack = stage / "Relocated test Çiçek 測試"
        result.extractall(unpack)
    work = stage / "Independent cwd Çiçek"
    work.mkdir()
    smoke(unpack / folder.name, work)


def release(frozen: Path, distribution: Path) -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    label = f"Dropcord-{version}-windows-x64"
    distribution.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="release-", dir=ROOT / ".build") as temporary:
        stage = Path(temporary)
        folder = stage / label
        folder.mkdir()
        shutil.copytree(frozen, folder / "bin")
        launcher = (ROOT / "Dropcord.cmd").read_text(encoding="ascii")
        (folder / "Dropcord.cmd").write_text(launcher, encoding="ascii", newline="\r\n")
        for doc in DOCS:
            target = folder / doc
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                (ROOT / doc).read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
            )
        notices(folder / "THIRD_PARTY_NOTICES")
        metadata = json.loads((PACKAGING / "build-inputs.json").read_text(encoding="utf-8"))
        (folder / "RELEASE.json").write_text(
            json.dumps(
                {
                    "version": version,
                    "platform": "windows-x64",
                    "drop_sha256": digest(folder / "bin" / "drop.exe"),
                    "inputs": metadata,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        (folder / "SHA256SUMS").write_text(
            "".join(
                f"{digest(file)}  {file.relative_to(folder).as_posix()}\n"
                for file in inventory(folder)
            ),
            encoding="utf-8",
            newline="\n",
        )
        archive = stage / f"{label}.zip"
        zip_release(folder, archive, stage)
        checksum = f"{digest(archive)}  {archive.name}\n"
        packaged = distribution / archive.name
        os.replace(archive, packaged)
        (distribution / f"{archive.name}.sha256").write_text(
            checksum, encoding="ascii", newline="\n"
        )
        print(packaged)
        print(checksum.rstrip())


if __name__ == "__main__":
    release(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve())
