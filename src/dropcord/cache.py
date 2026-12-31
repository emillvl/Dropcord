import os
import sqlite3
import stat
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from .errors import DropError, Exit
from .storage import finalize, reparse, stable_identity

_RETENTION = 24 * 60 * 60
_ORPHAN_AGE = 60 * 60
_APP_ID = 0x44524F50
_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, owner INTEGER NOT NULL, state TEXT NOT NULL,
    created REAL NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    identity TEXT NOT NULL, size INTEGER NOT NULL, kind TEXT NOT NULL, mtime_ns INTEGER NOT NULL,
    created REAL NOT NULL, state TEXT NOT NULL, referenced REAL, released REAL
);
CREATE INDEX IF NOT EXISTS eligible_files ON files(released, created);
"""


class FileClipboard(Protocol):
    def references(self) -> AbstractContextManager[list[Path]]: ...


@dataclass(slots=True)
class CleanResult:
    files: int = 0
    bytes: int = 0
    deferred: bool = False


class BusyLease(Exception):
    pass


@contextmanager
def lease_file(path: Path, mode: str) -> Iterator[None]:
    with path.open(mode) as handle:
        if "x" in mode:
            handle.write(b"\x00")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise BusyLease from error
        else:
            import fcntl

            try:
                getattr(fcntl, "flock")(
                    handle, getattr(fcntl, "LOCK_EX") | getattr(fcntl, "LOCK_NB")
                )
            except BlockingIOError as error:
                raise BusyLease from error
        yield


class Cache:
    def __init__(self, root: Path, *, clock: Callable[[], float] = time.time, target=2 * 1024**3):
        self.root = root.absolute()
        self.clock = clock
        self.target = target
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            for name in ("state", "cache", "cache/partial", "cache/staging", "cache/clipboard"):
                path = self.root / name
                self.check(path)
                path.mkdir(exist_ok=True)
                self.check(path)
            self.database = self.root / "state" / "registry.sqlite"
            self.check(self.database)
            if self.database.exists() and self._legacy_database():
                self.database = self.database.with_name("registry-python.sqlite")
                self.check(self.database)
            self._initialize()
        except (OSError, sqlite3.Error) as error:
            raise DropError(
                Exit.STORAGE, "Dropcord couldn't open its cache or cache database."
            ) from error

    def _legacy_database(self) -> bool:
        try:
            with self._connect() as connection:
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                return (app_id != _APP_ID and bool(tables)) or app_id not in {0, _APP_ID}
        except sqlite3.DatabaseError:
            return False

    def _initialize(self):
        try:
            with self._connect() as connection:
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if app_id not in {0, _APP_ID} or version > 1:
                    raise DropError(
                        Exit.STORAGE, "The cache database belongs to a different Dropcord version."
                    )
                connection.executescript(_SCHEMA)
                connection.execute(f"PRAGMA application_id = {_APP_ID}")
                connection.execute("PRAGMA user_version = 1")
        except sqlite3.DatabaseError as error:
            if getattr(error, "sqlite_errorcode", 0) not in {
                sqlite3.SQLITE_CORRUPT,
                sqlite3.SQLITE_NOTADB,
            }:
                raise
            # Open a new database because another process may still have the old one open.
            # Keep files whose ownership the new database can't verify.
            if self.database.name == "registry-recovered.sqlite":
                raise
            self.database = self.database.with_name("registry-recovered.sqlite")
            self.check(self.database)
            self._initialize()

    def check(self, path: Path) -> None:
        if not path.is_relative_to(self.root) or ".." in path.relative_to(self.root).parts:
            raise DropError(Exit.STORAGE, "Dropcord blocked a file path outside its cache.")
        for part in (path, *path.parents):
            try:
                info = part.lstat()
                if stat.S_ISLNK(info.st_mode) or reparse(info):
                    raise DropError(
                        Exit.STORAGE, "A cache path goes through a link or redirected folder."
                    )
            except FileNotFoundError:
                pass
            if part == self.root:
                break

    def _clipboard_identities(self, active: Sequence[Path]) -> set[str]:
        identities = set()
        for path in active:
            if path.drive.casefold() != self.root.drive.casefold() or str(path).startswith("\\\\"):
                # A clipboard path could refer to the same file under another volume name.
                raise DropError(
                    Exit.CLIPBOARD, "Dropcord couldn't verify the drive for a clipboard file."
                )
            try:
                for parent in reversed(path.parents):
                    info = parent.lstat()
                    if stat.S_ISLNK(info.st_mode) or reparse(info):
                        raise DropError(
                            Exit.CLIPBOARD,
                            "A clipboard path goes through a link or redirected folder.",
                        )
                identity = stable_identity(path.lstat())
            except FileNotFoundError:
                continue
            if not identity:
                raise DropError(
                    Exit.CLIPBOARD, "Dropcord couldn't verify a clipboard file's identity."
                )
            identities.add(identity)
        return identities

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.check(self.database)
        for suffix in ("-journal", "-wal", "-shm"):
            self.check(self.database.with_name(self.database.name + suffix))
        connection = sqlite3.connect(self.database, timeout=3)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection

    @contextmanager
    def job(self) -> Iterator["Job"]:
        job = Job(self, uuid4().hex)
        job.directory.mkdir()
        started = self.clock()
        try:
            with lease_file(job.lease, "x+b"):
                with self.transaction() as db:
                    db.execute(
                        "INSERT INTO jobs VALUES (?, ?, 'STAGING', ?, ?)",
                        (job.id, os.getpid(), started, started),
                    )
                try:
                    yield job
                except BaseException:
                    try:
                        job.state("FAILED")
                    except (DropError, OSError, sqlite3.Error):
                        pass  # The released OS lease is enough for later recovery.
                    raise
                finally:
                    self._clear_stage(job, keep_lease=True)
        finally:
            with self.transaction() as db:
                if self._clear_stage(job):
                    db.execute(
                        "DELETE FROM jobs WHERE id = ? AND id NOT IN (SELECT job FROM files)",
                        (job.id,),
                    )

    def _clear_stage(self, job: "Job", *, keep_lease=False) -> bool:
        try:
            self.check(job.directory)
            if not job.directory.exists():
                return True
            for path in job.directory.iterdir():
                self.check(path)
                if stat.S_ISREG(path.lstat().st_mode) and (not keep_lease or path != job.lease):
                    path.unlink()
            if not keep_lease:
                job.directory.rmdir()
            return True
        except (OSError, DropError):
            return False

    def sweep(self, clipboard: FileClipboard, *, full: bool = False) -> CleanResult:
        result = CleanResult()
        now = self.clock()
        limit = -1 if full else 24
        with self.transaction() as db:
            for (job_id,) in db.execute(
                "SELECT id FROM jobs WHERE updated <= ? ORDER BY updated LIMIT ?",
                (now - _ORPHAN_AGE, limit),
            ).fetchall():
                job = Job(self, job_id)
                try:
                    self.check(job.lease)
                    if job.lease.exists():
                        with lease_file(job.lease, "r+b"):
                            self._clear_stage(job, keep_lease=True)
                    if self._clear_stage(job):
                        db.execute(
                            "DELETE FROM jobs WHERE id = ? AND id NOT IN (SELECT job FROM files)",
                            (job_id,),
                        )
                except (BusyLease, OSError, DropError):
                    continue

        try:
            with self.transaction() as db, clipboard.references() as active:
                reported = set(active)
                identities = self._clipboard_identities(active)
                count, total = db.execute(
                    "SELECT count(*), coalesce(sum(size),0) FROM files"
                ).fetchone()
                if not full:
                    limit = 96 if total > self.target else 24
                rows = db.execute(
                    "SELECT path, job, identity, mtime_ns, size, released FROM files "
                    "ORDER BY coalesce(released, created), created LIMIT ?",
                    (limit,),
                ).fetchall()
                for relative, job_id, identity, mtime, size, released in rows:
                    path = self.root / relative
                    if path.parent != self.root / "cache" / "clipboard" / job_id:
                        result.deferred = True
                        continue
                    try:
                        self.check(path)
                        current = path.lstat()
                    except FileNotFoundError:
                        db.execute("DELETE FROM files WHERE path = ?", (relative,))
                        continue
                    except (OSError, DropError):
                        result.deferred = True
                        continue
                    if (
                        not identity
                        or stable_identity(current) != identity
                        or current.st_mtime_ns != mtime
                        or not stat.S_ISREG(current.st_mode)
                    ):
                        result.deferred = True
                        continue
                    if path in reported or identity in identities:
                        db.execute(
                            "UPDATE files SET state='CLIPBOARD_PINNED', referenced=?, released=NULL WHERE path=?",
                            (now, relative),
                        )
                    elif released is None:
                        db.execute(
                            "UPDATE files SET state='RETAINED', released=? WHERE path=?",
                            (now, relative),
                        )
                    elif now - released >= _RETENTION:
                        self._reclaim(db, job_id, path, relative, identity, size, mtime, result)
                db.execute(
                    "DELETE FROM jobs WHERE state='CLIPBOARD_PINNED' AND id NOT IN (SELECT job FROM files)"
                )
                if count > len(rows):
                    result.deferred = True
        except (DropError, OSError, sqlite3.Error):
            result.deferred = True
        return result

    def _reclaim(self, db, job_id, path, relative, identity, size, mtime, result):
        job = Job(self, job_id)
        try:
            self.check(job.lease)
            if job.lease.exists():
                with lease_file(job.lease, "r+b"):
                    self._delete_file(db, path, relative, identity, mtime)
            else:
                self._delete_file(db, path, relative, identity, mtime)
        except (BusyLease, OSError, DropError):
            result.deferred = True
            return
        result.files += 1
        result.bytes += size
        try:
            path.parent.rmdir()
        except OSError:
            pass

    def _delete_file(self, db, path, relative, identity, mtime):
        db.execute("UPDATE files SET state='RECLAIMABLE' WHERE path=?", (relative,))
        self.check(path)
        verified = path.lstat()
        if stable_identity(verified) != identity or verified.st_mtime_ns != mtime:
            raise DropError(Exit.STORAGE, "A cached file changed during cleanup.")
        db.execute("UPDATE files SET state='DELETING' WHERE path=?", (relative,))
        path.unlink()
        db.execute("DELETE FROM files WHERE path=?", (relative,))


@dataclass(slots=True)
class Job:
    cache: Cache
    id: str

    @property
    def directory(self) -> Path:
        return self.cache.root / "cache" / "staging" / self.id

    @property
    def lease(self) -> Path:
        return self.directory / ".lease"

    def state(self, state: str) -> None:
        with self.cache.transaction() as db:
            db.execute(
                "UPDATE jobs SET state=?, updated=? WHERE id=?",
                (state, self.cache.clock(), self.id),
            )

    def pin(self, files: Sequence[tuple[Path, str, str]]) -> list[Path]:
        destination = self.cache.root / "cache" / "clipboard" / self.id
        self.cache.check(destination)
        destination.mkdir()
        now = self.cache.clock()
        paths = []
        for staged, name, kind in files:
            actual = finalize(staged, destination, name)
            paths.append(actual)
            info = actual.lstat()
            with self.cache.transaction() as db:
                db.execute(
                    "INSERT INTO files VALUES (?, ?, ?, ?, ?, ?, ?, 'CLIPBOARD_PINNED', NULL, NULL)",
                    (
                        actual.relative_to(self.cache.root).as_posix(),
                        self.id,
                        stable_identity(info),
                        info.st_size,
                        kind,
                        info.st_mtime_ns,
                        now,
                    ),
                )
        self.state("CLIPBOARD_PINNED")
        return paths
