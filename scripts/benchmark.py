"""Measure a fresh source process against the same controlled fixture as pytest."""

import argparse
import ctypes
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def peak_mib() -> float:
    status = (ctypes.c_ulonglong * 9)()
    status[0] = ctypes.sizeof(status)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_process = kernel.GetCurrentProcess
    get_process.restype = ctypes.c_void_p
    query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    query.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)
    if not query(get_process(), status, ctypes.sizeof(status)):
        raise ctypes.WinError(ctypes.get_last_error())
    return status[1] / 1024**2


def worker(url: str, root: Path, out: Path) -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from dropcord import app, router, transfer
    from dropcord.cli import parse
    from dropcord.errors import DropError
    from dropcord.transfer import Transfer

    elapsed = {}
    start = time.perf_counter()
    cpu = time.process_time()

    def measure(message):
        if message.startswith("HTTP "):
            elapsed.setdefault("first_bytes_s", time.perf_counter() - start)
        if message.startswith("selected representation"):
            elapsed.setdefault("resolution_s", time.perf_counter() - start)

    writes = 0
    original = Transfer.write

    async def timed_write(self, response, seed=None):
        nonlocal writes
        before = time.perf_counter()
        await original(self, response, seed)
        writes += self.received
        elapsed["transfer_s"] = elapsed.get("transfer_s", 0.0) + time.perf_counter() - before

    transfer.Transfer.write = timed_write
    router.trace = app.trace = measure
    try:
        result = app.run_at(
            parse([url, "--out", str(out)]), root, fixture=("http", "127.0.0.1", urlsplit(url).port)
        )
    except DropError as error:
        print(str(error), file=sys.stderr)
        return error.code
    except KeyboardInterrupt:
        return 130
    elapsed.update(
        bytes=writes,
        total_s=time.perf_counter() - start,
        cpu_s=time.process_time() - cpu,
        peak_mib=peak_mib(),
    )
    print(json.dumps(elapsed))
    return result


def summary(data: list[dict]) -> dict:
    return {key: round(statistics.median(row[key] for row in data), 4) for key in data[0]}


def _verify_large(output, length, header):
    block = bytes(1024**2)
    expected = hashlib.sha256(header(length))
    for _ in range(length // len(block)):
        expected.update(block)
    with output.open("rb") as file:
        found = hashlib.file_digest(file, "sha256").hexdigest()
    if found != expected.hexdigest():
        raise RuntimeError("The large fixture failed full-file hash comparison")
    return found


def _cancel(url: str, root: Path, output: Path, fixture) -> float:
    startup = subprocess.STARTUPINFO()
    startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    task = subprocess.Popen(
        [sys.executable, __file__, "--worker", url, str(root), str(output)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        startupinfo=startup,
        creationflags=subprocess.CREATE_NEW_CONSOLE,
    )
    try:
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and not list(root.glob("cache/staging/*/*.part")):
            if task.poll() is not None:
                raise RuntimeError("The isolated console exited before the transfer began")
            time.sleep(0.02)
        if not list(root.glob("cache/staging/*/*.part")) or not fixture.counts["GET", "/stall.wav"]:
            raise RuntimeError("The transfer did not reach a partial file")
        sender = """
import ctypes, sys, time
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.FreeConsole()
if not k.AttachConsole(int(sys.argv[1])):
    raise ctypes.WinError(ctypes.get_last_error())
k.SetConsoleCtrlHandler(None, True)
if not k.GenerateConsoleCtrlEvent(0, 0):
    raise ctypes.WinError(ctypes.get_last_error())
time.sleep(.05)
k.FreeConsole()
"""
        start = time.perf_counter()
        subprocess.run(
            [sys.executable, "-c", sender, str(task.pid)],
            check=True,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        task.communicate(timeout=10)
        if task.returncode != 130 or output.exists() or list(root.glob("cache/staging/*/*.part")):
            raise RuntimeError(f"Ctrl+C acceptance failed, exit {task.returncode}")
        return time.perf_counter() - start
    finally:
        if task.poll() is None:
            task.kill()
            task.wait(timeout=3)


def benchmark(binary: Path, large: bool) -> None:
    sys.path.insert(0, str(ROOT / "tests"))
    from conftest import LARGE_WAV_BYTES, server, wav_header

    system = os.environ["SystemRoot"]
    clean = os.environ | {"PATH": f"{system}\\System32;{system}"}
    startup = []
    for _ in range(5):
        begin = time.perf_counter()
        subprocess.run([binary, "--help"], capture_output=True, env=clean, check=True, timeout=15)
        startup.append(time.perf_counter() - begin)
    report = {
        "platform": platform.platform(),
        "logical_cpu_count": os.cpu_count(),
        "frozen_help_median_s": round(statistics.median(startup), 4),
        "workloads": {},
    }
    run = ROOT / ".build" / ("bench-" + uuid4().hex)
    run.mkdir()
    with contextmanager(server.__wrapped__)() as fixture:
        workloads = {
            "small PNG": ("/img", 3),
            "medium BMP": ("/medium.bmp", 3),
            "large BMP": ("/large.bmp", 3),
            "concurrent collection": ("/gallery/concurrent", 3),
        }
        if large:
            workloads["over-2-GiB WAV"] = ("/over-2g.wav", 1)
        for index, (label, (url, repetitions)) in enumerate(workloads.items()):
            results = []
            for sample in range(repetitions):
                out = run / f"out-{index}-{sample}"
                result = subprocess.run(
                    [
                        sys.executable,
                        __file__,
                        "--worker",
                        fixture.base + url,
                        str(run / f"job-{index}-{sample}"),
                        str(out),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=170,
                    text=True,
                    encoding="utf-8",
                )
                results.append(json.loads(result.stdout.splitlines()[-1]))
                if url == "/over-2g.wav":
                    file = next(out.iterdir())
                    report["large_sha256"] = _verify_large(file, LARGE_WAV_BYTES, wav_header)
                    file.unlink()  # Generated acceptance data stays out of the release and workspace after verification.
            report["workloads"][label] = summary(results)
        report["peak_concurrent"] = fixture.peak
        report["ctrl_c_s"] = round(
            _cancel(fixture.base + "/stall.wav", run / "cancel", run / "cancel-out", fixture), 4
        )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        raise SystemExit(worker(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])))
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--large", action="store_true")
    options = parser.parse_args()
    benchmark(options.binary.resolve(strict=True), options.large)
