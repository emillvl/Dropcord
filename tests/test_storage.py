import os
import sqlite3
import struct
from contextlib import contextmanager

import pytest
from conftest import image_bytes

from dropcord.cache import Cache
from dropcord.clipboard import dibv5, dropfiles
from dropcord.errors import DropError, Exit
from dropcord.storage import save


class ReferenceList:
    def __init__(self):
        self.paths = []
        self.locked = False

    @contextmanager
    def references(self):
        if self.locked:
            raise DropError(Exit.CLIPBOARD, "busy")
        yield self.paths


def test_dropfiles_and_bitmap(tmp_path):
    image = tmp_path / "Çiçek.png"
    image.write_bytes(image_bytes(64, 72))
    other = tmp_path / "video.mp4"
    payload = dropfiles([image, other])
    assert struct.unpack_from("<IiiII", payload) == (20, 0, 0, 0, 1)
    assert payload[20:].decode("utf-16le").split("\x00") == [str(image), str(other), "", ""]
    bitmap = dibv5(image)
    assert struct.unpack_from("<IiiHH", bitmap) == (124, 64, -72, 1, 32)
    assert len(bitmap) == 124 + 64 * 72 * 4


def test_grace_starts_on_first_confirmed_absence_and_active_references_repin(tmp_path):
    now = 2.0
    cache = Cache(tmp_path / "managed", clock=lambda: now, target=1)
    clipboard = ReferenceList()
    with cache.job() as job:
        source = job.directory / "file.part"
        source.write_bytes(b"ready")
        clipboard.paths = job.pin([(source, "Ü.png", "image")])
        pinned = clipboard.paths[0]
    now += 7 * 86400
    assert cache.sweep(clipboard, full=True).files == 0 and pinned.is_file()
    clipboard.paths = []
    clipboard.locked = True
    assert cache.sweep(clipboard, full=True).deferred
    now += 7 * 86400
    clipboard.locked = False
    assert cache.sweep(clipboard, full=True).files == 0 and pinned.is_file()
    now += 3600
    clipboard.paths = [pinned]
    assert cache.sweep(clipboard, full=True).files == 0 and pinned.is_file()
    now += 2 * 86400
    clipboard.paths = []
    assert cache.sweep(clipboard, full=True).files == 0 and pinned.is_file()
    now += 86401
    result = cache.sweep(clipboard, full=True)
    assert result.files == 1 and result.bytes == 5 and not pinned.exists()


def test_active_and_replaced_file_never_reclaimed(tmp_path):
    now = 100.0
    cache = Cache(tmp_path / "managed", clock=lambda: now)
    clipboard = ReferenceList()
    with cache.job() as job:
        staged = job.directory / "a.part"
        staged.write_bytes(b"original")
        path = job.pin([(staged, "a.png", "image")])[0]
        now += 86401
        cache.sweep(clipboard, full=True)
        now += 86401
        assert cache.sweep(clipboard, full=True).deferred
        assert path.exists() and job.lease.exists()
    path.unlink()
    path.write_bytes(b"unrelated file")
    assert cache.sweep(clipboard, full=True).deferred
    assert path.read_bytes() == b"unrelated file"


def test_legacy_and_corrupted_registries_kept(tmp_path):
    first = tmp_path / "legacy"
    (first / "state").mkdir(parents=True)
    previous = first / "state" / "registry.sqlite"
    with sqlite3.connect(previous) as db:
        db.executescript("PRAGMA user_version=2; CREATE TABLE media (id TEXT);")
    before = previous.read_bytes()
    assert Cache(first).database.name == "registry-python.sqlite"
    assert previous.read_bytes() == before
    second = tmp_path / "corrupt"
    (second / "state").mkdir(parents=True)
    damaged = second / "state" / "registry.sqlite"
    damaged.write_bytes(b"damaged database")
    assert Cache(second).database.name == "registry-recovered.sqlite"
    assert damaged.read_bytes() == b"damaged database"


def test_output_and_cleanup_ownership(tmp_path):
    cache = Cache(tmp_path / "managed")
    existing = tmp_path / "work"
    existing.mkdir()
    (existing / "name.png").write_bytes(b"existing")
    with cache.job() as job:
        source = job.directory / "download.part"
        source.write_bytes(b"validated bytes")
        output = save(source, existing, "name.png", cache.root)
        assert output.name == "name (2).png"
    cache.sweep(ReferenceList(), full=True)
    assert output.read_bytes() == b"validated bytes"
    assert (existing / "name.png").read_bytes() == b"existing"
    assert not list(existing.glob("*.part"))


@pytest.mark.skipif(os.name != "nt", reason="Windows junction")
def test_junction_target_survives(tmp_path):
    import subprocess

    now = 2.0
    cache = Cache(tmp_path / "managed", clock=lambda: now)
    clipboard = ReferenceList()
    with cache.job() as job:
        source = job.directory / "file.part"
        source.write_bytes(b"ready")
        pinned = job.pin([(source, "image.png", "image")])[0]
    cache.sweep(clipboard, full=True)
    now += 86401
    other = tmp_path / "unrelated"
    other.mkdir()
    external = other / pinned.name
    pinned.rename(external)
    pinned.parent.rmdir()
    system = os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe")
    subprocess.run(
        [system, "/d", "/c", "mklink", "/J", str(pinned.parent), str(other)],
        check=True,
        capture_output=True,
    )
    try:
        assert cache.sweep(clipboard, full=True).deferred
        assert external.read_bytes() == b"ready"
    finally:
        pinned.parent.rmdir()
